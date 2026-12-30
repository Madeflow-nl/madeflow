"""Een gelezen inkoopfactuur omzetten in echte factuurregels, en de prijzen doorzetten.

Drie stappen die los van elkaar te draaien zijn: de gelezen kop en regels opslaan, de
regels koppelen aan leveringen (``factuur_match``), en pas als de bakker akkoord is de
prijzen op de leveringsregels zetten. Die laatste stap is bewust een aparte handeling:
de factuur mag niets stilzwijgend veranderen aan wat de bakker zelf vastlegde.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.translation import gettext as _

from recipes.models import Ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
)
from sourcing.services.factuur_extract import FactuurExtractie, FactuurRegel
from sourcing.services.factuur_match import leverdatum_van, onzekere_koppelingen
from sourcing.services.kostprijs import werk_kostprijzen_bij
from sourcing.services.levering_handmatig import supplier_op_naam
from sourcing.services.levering_intake import gelezen_leveringsdatum
from sourcing.services.vragen import (
    Vraag,
    onbeantwoord,
    oudere_onzekere,
    prijsvragen,
    verwerk_btw,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser


def _to_decimal(waarde: float | None) -> Decimal | None:
    """Een gelezen getal -> Decimal (via str, geen float-ruis), of ``None``."""
    if waarde is None:
        return None
    try:
        return Decimal(str(waarde))
    except (InvalidOperation, ValueError):
        return None


def _geldige_prijs_soort(waarde: str) -> str:
    """Fail-closed: alleen een bekende prijs-soort; anders leeg (= onbekend)."""
    return waarde if waarde in PrijsSoort.values else ""


def _bouw_regel(factuur: Inkoopfactuur, regel: FactuurRegel, index: int) -> InkoopfactuurRegel:
    """Bouw één (nog niet opgeslagen) factuurregel uit een gelezen regel."""
    leverdatum = gelezen_leveringsdatum(regel.leverdatum)
    if leverdatum is not None and leverdatum > factuur.factuurdatum:
        leverdatum = None
    return InkoopfactuurRegel(
        factuur=factuur,
        leverdatum=leverdatum,
        ruwe_naam=regel.ruwe_naam,
        hoeveelheid=_to_decimal(regel.hoeveelheid),
        eenheid=(regel.eenheid or "").strip(),
        prijs=_to_decimal(regel.prijs),
        prijs_soort=_geldige_prijs_soort(regel.prijs_soort),
        prijs_incl_btw=regel.prijs_incl_btw,
        display_order=index,
    )


@transaction.atomic
def apply_extractie_to_factuur(factuur: Inkoopfactuur, extractie: FactuurExtractie) -> int:
    """Schrijf de gelezen kop + regels naar de factuur en geef het aantal regels terug.

    Idempotent: eerder gelezen regels worden vervangen, zodat de worker kan herdraaien.
    Een handmatig gelegde koppeling gaat daarbij verloren; dat is de bedoeling, want de
    regels zelf zijn dan ook opnieuw gelezen. Fail-closed: een onleesbare factuur levert
    geen regels, het bestand blijft als bewijs staan.
    """
    # audit: geen gebruikersactie - achtergrond-worker; de upload logt in de view.
    factuur.regels.all().delete()

    leverancier = (extractie.leverancier or "").strip()
    if leverancier and not factuur.supplier_id:
        # Hoofdletter-ongevoelig: leest de AI "LANDGOUD", dan is dat dezelfde molen als de
        # "Landgoud" waaronder de bakker zijn leveringen invoert. Een tweede rij zou de
        # koppeling stukmaken en de inkoop dubbel in de massabalans kunnen zetten.
        factuur.supplier = supplier_op_naam(factuur.tenant, leverancier)

    gelezen_datum = gelezen_leveringsdatum(extractie.factuurdatum)
    if gelezen_datum is not None:
        factuur.factuurdatum = gelezen_datum
    if extractie.factuurnummer:
        factuur.factuurnummer = extractie.factuurnummer.strip()[:100]
    factuur.totaal = _to_decimal(extractie.totaal)
    factuur.totaal_incl_btw = extractie.totaal_incl_btw
    factuur.save(
        update_fields=[
            "supplier",
            "factuurdatum",
            "factuurnummer",
            "totaal",
            "totaal_incl_btw",
            "updated_at",
        ]
    )

    if not extractie.leesbaar:
        return 0

    regels = [
        _bouw_regel(factuur, regel, index)
        for index, regel in enumerate(extractie.regels)
        if regel.ruwe_naam
    ]
    InkoopfactuurRegel.objects.bulk_create(regels)
    return len(regels)


def regel_bedrag(regel: InkoopfactuurRegel) -> Decimal | None:
    """Wat deze regel volgens de factuur kost, of ``None`` als dat niet vaststaat.

    Waarheids-contract: een regeltotaal is het bedrag zelf; een stuksprijs maal het
    aantal; een kiloprijs maal het gewicht, en dat laatste alleen als de eenheid zich
    naar kilo's laat brengen. Een prijs zonder soort levert nooit een bedrag op, want dan
    is het getal betekenisloos.

    ``per_colli`` rekent hier hetzelfde als ``per_stuk``: op een factuurregel is het aantal
    de geleverde colli, dus prijs maal aantal. Het verschil tussen de twee zit in de
    pakbon-regel (per binnenste stuk tegen per doos) en die heeft zijn eigen controle.
    """
    if regel.prijs is None or not regel.prijs_soort:
        return None
    if regel.prijs_soort == PrijsSoort.REGEL_TOTAAL:
        return regel.prijs
    if regel.hoeveelheid is None:
        return None
    if regel.prijs_soort in (PrijsSoort.PER_STUK, PrijsSoort.PER_COLLI):
        return regel.prijs * regel.hoeveelheid
    grams = to_grams(regel.hoeveelheid, regel.eenheid).grams
    if grams is None:
        return None
    return (regel.prijs * grams / Decimal("1000")).quantize(Decimal("0.01"))


@dataclass(frozen=True)
class FactuurTotalen:
    """De getallen onderaan het afstemscherm, met de btw-grondslag erbij.

    ``regels_incl_btw`` is ``True`` als alle regels inclusief btw staan, ``False`` als ze
    allemaal exclusief staan, en ``None`` bij een mengsel. ``grondslag_gelijk`` zegt of de
    regels op dezelfde grondslag staan als het factuurtotaal; staat dat op ``False``, dan
    is het verschil tussen totaal en som grotendeels btw en geen gat in de invoer.
    """

    factuurtotaal: Decimal | None
    gekoppeld: Decimal
    open_bedrag: Decimal
    onbekende_regels: int
    regels_incl_btw: bool | None
    grondslag_gelijk: bool


def bereken_totalen(factuur: Inkoopfactuur) -> FactuurTotalen:
    """Factuurtotaal tegenover wat er aan leveringen hangt: de controle op de eigen invoer.

    ``gekoppeld`` telt de regels die aan een levering hangen, ``open_bedrag`` de rest.
    Regels waarvan het bedrag niet vaststaat (prijs zonder soort, kiloprijs op een
    niet-weegbare eenheid) tellen in geen van beide mee en worden apart geteld, zodat een
    kloppend ogend totaal nooit een gat verbergt.
    """
    gekoppeld = Decimal("0")
    open_bedrag = Decimal("0")
    onbekend = 0
    grondslagen: set[bool] = set()
    for regel in factuur.regels.all():
        bedrag = regel_bedrag(regel)
        if bedrag is None:
            onbekend += 1
            continue
        grondslagen.add(regel.prijs_incl_btw)
        if regel.leveringsregel_id is not None:
            gekoppeld += bedrag
        else:
            open_bedrag += bedrag

    regels_incl_btw = grondslagen.pop() if len(grondslagen) == 1 else None
    return FactuurTotalen(
        factuurtotaal=factuur.totaal,
        gekoppeld=gekoppeld,
        open_bedrag=open_bedrag,
        onbekende_regels=onbekend,
        regels_incl_btw=regels_incl_btw,
        grondslag_gelijk=regels_incl_btw is not None and regels_incl_btw == factuur.totaal_incl_btw,
    )


_TOLERANTIE = Decimal("0.05")
_MAX_BTW = Decimal("1.21")


class PrijsVragen(Exception):
    """De factuur heeft onlogische prijzen; er is niets overgenomen tot de bakker antwoordt."""

    def __init__(self, vragen: list[Vraag]) -> None:
        super().__init__("; ".join(vraag.titel for vraag in vragen))
        self.vragen = vragen


def factuur_rekent_rond(factuur: Inkoopfactuur) -> bool:
    """Tellen de regels op tot het factuurtotaal? Onbekend telt als nee.

    Staat het totaal incl. btw en staan de regels excl., dan is het verschil hooguit 21%.
    """
    totalen = bereken_totalen(factuur)
    if totalen.factuurtotaal is None or totalen.onbekende_regels:
        return False
    som = totalen.gekoppeld + totalen.open_bedrag
    if totalen.grondslag_gelijk:
        return abs(som - totalen.factuurtotaal) <= _TOLERANTIE
    if totalen.regels_incl_btw is False:
        # Precies gelijk: dan zijn de regels waarschijnlijk ook incl. btw, en verkeerd gelezen.
        return som + _TOLERANTIE < totalen.factuurtotaal <= som * _MAX_BTW + _TOLERANTIE
    return False


@transaction.atomic
def neem_prijzen_over(
    factuur: Inkoopfactuur,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    antwoorden: Mapping[str, str] | None = None,
) -> int:
    """Zet de prijzen van de gekoppelde factuurregels op de leveringsregels.

    Waarheids-contract: alleen regels met een prijs én een prijs-soort landen; een getal
    zonder soort is betekenisloos en wordt overgeslagen. Aantallen worden nooit
    aangepast: als de factuur een ander aantal noemt, ziet de bakker dat en beslist zelf,
    want die weet wat er werkelijk in de kar lag. De factuur gaat alleen op 'verwerkt' als
    er ook echt iets geland is; anders zou een lege factuur in het overzicht identiek
    lezen aan een afgeronde. Daarna lopen de prijzen door naar ``Ingredient.cost_per_kg``.
    Is een prijs onlogisch en staat er geen antwoord in ``antwoorden``, dan ``PrijsVragen`` en
    wordt alles teruggedraaid.
    """
    # audit: geen gebruikersactie - de view die dit aanroept logt de handeling.
    aantal = 0
    geland: list[Leveringsregel] = []
    for regel in factuur.regels.select_related(
        "leveringsregel__levering__tenant",
        "leveringsregel__levering__supplier",
        "leveringsregel__ingredient",
    ).all():
        leveringsregel = regel.leveringsregel
        if leveringsregel is None or regel.prijs is None or not regel.prijs_soort:
            continue
        leveringsregel.inkoopprijs = regel.prijs
        leveringsregel.prijs_soort = regel.prijs_soort
        leveringsregel.prijs_incl_btw = regel.prijs_incl_btw
        leveringsregel.save(update_fields=["inkoopprijs", "prijs_soort", "prijs_incl_btw"])
        geland.append(leveringsregel)
        aantal += 1

    if aantal:
        factuur.status = FactuurStatus.VERWERKT
        factuur.save(update_fields=["status", "updated_at"])
        antwoorden = antwoorden or {}
        onzeker = onzekere_koppelingen(factuur)
        vragen = prijsvragen(geland, rond=factuur_rekent_rond(factuur), onzeker=onzeker)
        if onbeantwoord(vragen, antwoorden):
            raise PrijsVragen(vragen)
        overslaan = verwerk_btw(geland, antwoorden) | oudere_onzekere(geland, onzeker)
        incl = {r.pk for r in geland if r.prijs_incl_btw}
        # Ook op de factuurregel: die is bij een latere berekening de bron van de prijs.
        factuur.regels.filter(leveringsregel_id__in=incl).update(prijs_incl_btw=True)
        werk_kostprijzen_bij(geland, actor=actor, overslaan=overslaan)
    return aantal


class FactuurregelLeveringError(ValueError):
    """Van deze factuurregel valt geen levering te maken; er is niets aangemaakt."""


@transaction.atomic
def maak_levering_uit_factuurregel(
    regel: InkoopfactuurRegel, ingredient: Ingredient
) -> Leveringsregel:
    """Maak alsnog een levering voor een factuurregel die er geen had (de inhaalslag).

    De factuur is dan de bron: aantal en eenheid komen van de regel, de leveringsdatum uit
    de leverdatum op de regel (anders de factuurdatum), en de levering krijgt ``bron=FACTUUR`` zodat bij een SKAL-controle
    zichtbaar blijft waar hij vandaan komt. De koppeling wordt meteen als alias geleerd,
    zodat dezelfde naam van dezelfde leverancier de volgende keer vanzelf matcht.

    Fail-closed: een regel die al een levering heeft, een factuur zonder leverancier, een
    ingredient van een andere tenant of een ontbrekend aantal levert niets op.
    """
    # audit: geen gebruikersactie - de view die dit aanroept logt de handeling.
    # Functie-lokale import: match importeert uit dezelfde laag.
    from sourcing.services.match import learn_alias

    factuur = regel.factuur
    if regel.leveringsregel_id is not None:
        raise FactuurregelLeveringError(_("Deze regel hangt al aan een levering."))
    if factuur.supplier_id is None:
        raise FactuurregelLeveringError(_("Deze factuur heeft nog geen leverancier."))
    if ingredient.tenant_id != factuur.tenant_id:
        raise FactuurregelLeveringError(_("Onbekend ingredient."))
    if regel.hoeveelheid is None or regel.hoeveelheid <= 0:
        raise FactuurregelLeveringError(_("Deze regel heeft geen bruikbaar aantal."))

    levering = Levering.objects.create(
        tenant=factuur.tenant,
        supplier=factuur.supplier,
        leveringsdatum=leverdatum_van(regel) or factuur.factuurdatum,
        bron=LeveringBron.FACTUUR,
        status=LeveringStatus.BEVESTIGD,
    )
    leveringsregel = Leveringsregel.objects.create(
        levering=levering,
        ingredient=ingredient,
        ruwe_naam=regel.ruwe_naam or ingredient.name,
        hoeveelheid=regel.hoeveelheid,
        eenheid=regel.eenheid,
        is_organic=ingredient.is_organic,
        inkoopprijs=regel.prijs,
        prijs_soort=regel.prijs_soort,
        prijs_incl_btw=regel.prijs_incl_btw,
    )
    regel.leveringsregel = leveringsregel
    regel.save(update_fields=["leveringsregel"])
    # Zelflerend: de volgende factuur van deze leverancier koppelt vanzelf. Bewust
    # learn_alias en niet learn_inhoud: die laatste zet inhoud-per-stuk en bio in de
    # defaults van een update_or_create, en zou een eerder geleerd stuksgewicht
    # (25 kg per zak) met de lege waarden van deze regel overschrijven. Dan valt het
    # ingredient stil uit de massabalans.
    learn_alias(leveringsregel)
    return leveringsregel
