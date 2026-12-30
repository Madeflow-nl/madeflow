"""De inkoopprijs van een bevestigde levering doorzetten naar ``Ingredient.cost_per_kg``.

Twee momenten roepen dit aan: het bevestigen van een levering (``levering_bevestigen``) en het
overnemen van de prijzen uit een inkoopfactuur (``factuur_intake``). De laatste inkoop telt; de
herkomst staat per wijziging in ``IngredientChangeLog`` en beslist wat "de laatste" is.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.ingredient_crud import update_ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.models import (
    FactuurStatus,
    InkoopfactuurRegel,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    RegelControleStatus,
    RegelSoort,
)
from sourcing.services.pakbon_controle import bedrag_volgens_soort
from sourcing.services.pakbon_controle_opslag import naar_invoer

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

# Daarboven is het vrijwel zeker een leesfout (colliprijs op een grammengewicht).
MAX_KILOPRIJS = Decimal("1000")
_CENT = Decimal("0.01")
_KILO = Decimal("1000")
# Alleen massa: een liter is geen kilo, en een lepel of lege eenheid is geen gewicht.
_MASSA_EENHEDEN = frozenset({"kg", "kg.", "kilo", "kilogram", "g", "gr", "gram"})


def _telt_in_massa(eenheid: str) -> bool:
    return eenheid.strip().lower() in _MASSA_EENHEDEN


def _gewicht_g(regel: Leveringsregel) -> Decimal | None:
    """Het bekende gewicht: het bevestigde netto, anders een aantal dat zelf in kg of g staat.

    "250 kg" op de bon is het gewicht; daar valt niets aan te bevestigen. Het veld
    ``netto_gewicht_g`` zelf wordt hier nooit gezet. Spreekt een netto die kilo's tegen (de
    62.500 kg van 18 november 2026), of ligt een netto uit de verpakking boven de grens van de
    bevestiging, dan staat het gewicht niet vast. Dat laatste vangt een levering die met een
    reden toch bevestigd is en daarna alsnog een factuur krijgt.
    """
    # Functie-lokaal: levering_bevestigen importeert deze module.
    from sourcing.services.levering_bevestigen import MAX_REGEL_KG

    netto = regel.netto_gewicht_g
    if _telt_in_massa(regel.eenheid):
        eigen = to_grams(regel.hoeveelheid, regel.eenheid).grams
        if eigen is None or eigen <= 0:
            return None
        if netto is None:
            return eigen
        return eigen if abs(eigen - netto) <= 1 else None
    if netto is None or netto <= 0 or netto > MAX_REGEL_KG * _KILO:
        return None
    return netto


def _factuur_past_bij_levering(factuurregel: InkoopfactuurRegel, regel: Leveringsregel) -> bool:
    """Gaat het factuurbedrag over dezelfde hoeveelheid als het bevestigde gewicht?"""
    if factuurregel.hoeveelheid is None:
        return False
    eenheid = factuurregel.eenheid.strip()
    # Nooit to_grams(""): dat valt terug op grammen.
    gram = to_grams(factuurregel.hoeveelheid, eenheid).grams if eenheid else None
    if gram is not None:
        return gram == _gewicht_g(regel)
    if factuurregel.hoeveelheid != regel.hoeveelheid:
        return False
    # "10 zak" op de factuur is geen "10 kg" op de levering, ook al is het getal gelijk. Zonder
    # eenheid is alleen een regeltotaal veilig.
    regel_in_maat = bool(regel.eenheid.strip()) and to_grams(1, regel.eenheid).grams is not None
    return not regel_in_maat or (
        not eenheid and factuurregel.prijs_soort == PrijsSoort.REGEL_TOTAAL
    )


def _verwerkte_factuurregels(regels: list[Leveringsregel]) -> dict[int, InkoopfactuurRegel]:
    """Per leveringsregel de factuurregel waar de huidige prijs vandaan komt, in één query.

    Ook bij het bevestigen nodig: de factuur kan al verwerkt zijn toen de levering nog concept was.
    Past de bakker de prijs daarna zelf aan, dan is de leveringsregel weer de bron.
    """
    per_id = {regel.pk: regel for regel in regels}
    uit: dict[int, InkoopfactuurRegel] = {}
    for factuurregel in InkoopfactuurRegel.objects.filter(
        leveringsregel_id__in=per_id, factuur__status=FactuurStatus.VERWERKT
    ).select_related("factuur"):
        regel = per_id[factuurregel.leveringsregel_id or 0]
        if (
            factuurregel.factuur.tenant_id == regel.levering.tenant_id
            and factuurregel.prijs == regel.inkoopprijs
            and factuurregel.prijs_soort == regel.prijs_soort
        ):
            uit.setdefault(regel.pk, factuurregel)
    return uit


def _rood_zonder_bewijs(regel: Leveringsregel, factuurregel: InkoopfactuurRegel | None) -> bool:
    """Een bonregel die niet klopte; alleen een factuur in kilo's over dit gewicht zet dat recht.

    "4 zak" op de factuur bewijst niets: juist het gewicht van die zakken was twijfelachtig.
    """
    if regel.controle_status != RegelControleStatus.ROOD:
        return False
    if factuurregel is None or factuurregel.hoeveelheid is None:
        return True
    if not _telt_in_massa(factuurregel.eenheid):
        return True
    return to_grams(factuurregel.hoeveelheid, factuurregel.eenheid).grams != _gewicht_g(regel)


def _bedrag_wijkt_af(regel: Leveringsregel, bedrag: Decimal) -> bool:
    """Staat er een ander bedrag op de bon dan prijs keer gewicht (korting, ontbrekende zak)?

    Alleen als het aantal zelf het gewicht is ("250 kg"). Een krat citroenen wordt gewogen: dan
    wijkt het bedrag altijd iets af van het nominale gewicht en klopt de kiloprijs gewoon.
    """
    if regel.bedrag is None or not _telt_in_massa(regel.eenheid):
        return False
    return abs(regel.bedrag - bedrag) > _CENT


def _bedrag(regel: Leveringsregel, factuurregel: InkoopfactuurRegel | None) -> Decimal | None:
    """Wat het bevestigde gewicht van deze regel kostte, excl. btw; ``None`` = niet vast te stellen.

    ``per_stuk`` betekent op een factuur per geleverd stuk en op een pakbon per binnenste stuk,
    dus komt de prijs van een factuur, dan rekent de factuurregel.
    """
    # Functie-lokaal: factuur_intake importeert deze module.
    from sourcing.services.factuur_intake import regel_bedrag

    bron_prijs = factuurregel.prijs if factuurregel is not None else regel.inkoopprijs
    bron = factuurregel if factuurregel is not None else regel
    if bron_prijs is None or bron_prijs <= 0 or not bron.prijs_soort or bron.prijs_incl_btw:
        return None
    gram = _gewicht_g(regel)
    if gram is None:
        return None
    if bron.prijs_soort == PrijsSoort.PER_KG:
        return bron_prijs * gram / _KILO
    # Ook liters: "20 l" met een prijs per can van 10 l is dezelfde valkuil. Nooit to_grams("").
    is_maat = bool(bron.eenheid.strip()) and to_grams(1, bron.eenheid).grams is not None
    if bron.prijs_soort != PrijsSoort.REGEL_TOTAAL and is_maat:
        # "400 kg" met een prijs per zak: prijs x 400 is onzin, tenzij de bon zelf rondrekent.
        if factuurregel is not None or regel.controle_status != RegelControleStatus.GROEN:
            return None
    if factuurregel is not None:
        if not _factuur_past_bij_levering(factuurregel, regel):
            return None
        return regel_bedrag(factuurregel)
    return bedrag_volgens_soort(naar_invoer(regel))


def _bruikbaar(regel: Leveringsregel, *, ook_concept: bool) -> bool:
    """Alleen een bevestigde productregel met een eigen ingredient."""
    levering = regel.levering
    return (
        (
            levering.status == LeveringStatus.BEVESTIGD
            or (ook_concept and levering.status == LeveringStatus.CONCEPT)
        )
        and levering.leveringsdatum <= timezone.localdate()
        and regel.regel_soort == RegelSoort.PRODUCT
        and regel.ingredient is not None
        and regel.ingredient.tenant_id == levering.tenant_id
    )


def laatste_prijslog(ingredient: Ingredient) -> IngredientChangeLog | None:
    """De jongste changelogregel die iets over de kostprijs of de herkomst ervan zegt."""
    return (
        IngredientChangeLog.objects.filter(ingredient=ingredient)
        .filter(Q(changes__has_key="cost_per_kg") | Q(changes__has_key="herkomst"))
        .order_by("-created_at", "-pk")
        .first()
    )


def mag_overschrijven(
    ingredient: Ingredient, leveringsdatum: date, laatste: IngredientChangeLog | None
) -> bool:
    """Is deze inkoop nieuwer dan waar de huidige kostprijs vandaan komt?

    - nog geen prijs: ja; bewust 0,00 (water, gratis graan): nooit;
    - prijs uit een levering: ja als deze levering niet ouder is;
    - met de hand ingevuld: alleen een levering van NA de dag van invullen;
    - geen spoor (import, beheer, of aangemaakt voordat de beginprijs werd gelogd): alleen een
      levering van NA de dag van aanmaken. Een rare sprong wordt toch al een vraag.
    """
    if ingredient.cost_per_kg is None:
        return True
    if ingredient.cost_per_kg == 0:
        return False
    if laatste is None:
        return leveringsdatum > timezone.localtime(ingredient.created_at).date()
    herkomst = laatste.changes.get("herkomst")
    if herkomst:
        vorige = parse_date(str(herkomst.get("datum", "")))
        return vorige is not None and leveringsdatum >= vorige
    return leveringsdatum > timezone.localtime(laatste.created_at).date()


@dataclass(frozen=True)
class Voorstel:
    """De kiloprijs van één ingrediënt op één levering; ``regel`` is de eerste regel ervan."""

    regel: Leveringsregel
    prijs: Decimal
    uit_factuur: bool
    #: Het bedrag op de bon past niet bij prijs keer gewicht; dan rekent niemand zelf iets uit.
    bedrag_wijkt_af: bool = False


def bereken_voorstellen(
    regels: Iterable[Leveringsregel], *, ook_concept: bool = False, ook_te_hoog: bool = False
) -> list[Voorstel]:
    """De kiloprijzen die uit deze regels volgen, oudste levering eerst; schrijft niets.

    Waarheids-contract: alleen bevestigde productregels met een bekend gewicht (``_gewicht_g``),
    een bekende prijs-soort en een prijs excl. btw. Wat niet vaststaat geeft geen voorstel. Staat
    een ingredient meerdere keren op een levering, dan telt het gewogen gemiddelde. Een prijs die
    op 0,00 uitkomt of boven ``MAX_KILOPRIJS`` ligt valt af (``ook_te_hoog`` is er voor de vraag
    daarover). Een rode bonregel telt alleen met een verwerkte factuurregel. ``ook_concept`` is er voor de
    vragen vóór het bevestigen.
    """
    bruikbaar = [
        regel
        for regel in regels
        if regel.inkoopprijs is not None
        and regel.prijs_soort
        and _bruikbaar(regel, ook_concept=ook_concept)
    ]
    if not bruikbaar:
        return []
    factuurregels = _verwerkte_factuurregels(bruikbaar)
    # Datum voorop: bij een verzamelfactuur komt de nieuwste levering als laatste.
    groepen: dict[tuple[date, int, int], list[tuple[Leveringsregel, Decimal, Decimal]]] = {}
    afwijkend: set[tuple[date, int, int]] = set()
    for regel in bruikbaar:
        if _rood_zonder_bewijs(regel, factuurregels.get(regel.pk)):
            continue
        bedrag = _bedrag(regel, factuurregels.get(regel.pk))
        gram = _gewicht_g(regel)
        if bedrag is None or gram is None or regel.ingredient_id is None:
            continue
        sleutel = (regel.levering.leveringsdatum, regel.levering_id, regel.ingredient_id)
        groepen.setdefault(sleutel, []).append((regel, bedrag, gram))
        if regel.pk not in factuurregels and _bedrag_wijkt_af(regel, bedrag):
            afwijkend.add(sleutel)

    voorstellen: list[Voorstel] = []
    for sleutel in sorted(groepen):
        groep = groepen[sleutel]
        bedrag = sum((b for _r, b, _g in groep), Decimal("0"))
        gram = sum((g for _r, _b, g in groep), Decimal("0"))
        prijs = (bedrag * _KILO / gram).quantize(_CENT, rounding=ROUND_HALF_UP)
        if prijs > 0 and (ook_te_hoog or prijs <= MAX_KILOPRIJS):
            uit_factuur = any(regel.pk in factuurregels for regel, _b, _g in groep)
            voorstellen.append(Voorstel(groep[0][0], prijs, uit_factuur, sleutel in afwijkend))
    return voorstellen


def werk_kostprijzen_bij(
    regels: Iterable[Leveringsregel],
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    overslaan: Collection[tuple[int, int]] = (),
) -> int:
    """Schrijf de voorstellen naar ``Ingredient.cost_per_kg``; geeft het aantal prijzen terug.

    ``overslaan``: (levering, ingrediënt) waarvan de bakker de oude prijs wil houden.
    """
    # audit: geen gebruikersactie - de aanroeper logt; IngredientChangeLog draagt de herkomst.
    voorstellen = [
        v
        for v in bereken_voorstellen(regels)
        if (v.regel.levering_id, v.regel.ingredient_id) not in overslaan
    ]
    if not voorstellen:
        return 0
    aantal = 0
    with transaction.atomic():
        # Alles in één keer en op id vergrendelen: twee gelijktijdige akkoorden wachten dan op
        # elkaar in plaats van elkaar vast te zetten.
        ingredienten = {
            ingredient.pk: ingredient
            for ingredient in Ingredient.objects.select_for_update()
            .filter(
                tenant_id=voorstellen[0].regel.levering.tenant_id,
                pk__in={v.regel.ingredient_id for v in voorstellen},
            )
            .order_by("pk")
        }
        for voorstel in voorstellen:
            levering = voorstel.regel.levering
            ingredient = ingredienten.get(voorstel.regel.ingredient_id or 0)
            if ingredient is None or not mag_overschrijven(
                ingredient, levering.leveringsdatum, laatste_prijslog(ingredient)
            ):
                continue
            update_ingredient(
                ingredient,
                levering.tenant,
                cost_per_kg=voorstel.prijs,
                user=actor,
                herkomst={
                    "bron": "inkoopfactuur" if voorstel.uit_factuur else "levering",
                    "levering_id": levering.pk,
                    "datum": levering.leveringsdatum.isoformat(),
                    "leverancier": levering.supplier.name if levering.supplier else "",
                },
            )
            aantal += 1
    return aantal
