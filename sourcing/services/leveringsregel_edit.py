"""Edit-service: inhoud-per-stuk + prijs op een pakbonregel opslaan en netto berekenen.

De bakker bevestigt op het controle-scherm wat één stuk weegt (een getal + eenheid) en
optioneel de inkoopprijs. ``set_regel_inhoud`` legt dat vast en berekent het canonieke
``netto_gewicht_g`` (grammen) dat de massabalans gebruikt. ``learn_inhoud`` onthoudt de
bevestigde inhoud-per-stuk op de leverancier-alias (zuster van ``learn_alias``), zodat de
volgende pakbon van dezelfde leverancier meteen goed voorgevuld staat.

Fail-closed (ADR-0002 regel 2): de cross-field regel "een gewichtseenheid vereist een
positief getal" zit zowel aan de buitendeur (``RegelInhoudSerializer``, nette 400) als hier
als vangnet (``ValueError``) voor callers die de serializer overslaan. Een lege of niet-massa
eenheid levert geen netto (puur-stuks) - nooit een verzonnen gewicht.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils.translation import gettext as _

from recipes.models import Ingredient
from recipes.services.recipe_import.units import to_grams
from sourcing.models import (
    Leveringsregel,
    LeveringStatus,
    RegelSoort,
    SupplierIngredientAlias,
)
from sourcing.services.pakbon_controle_opslag import controleer_levering, hercontroleer
from sourcing.services.pakbon_normalize import canonieke_sleutel


def veld_snapshot(regel: Leveringsregel, velden: Sequence[str]) -> dict[str, Any]:
    """Momentopname van de genoemde regelvelden, als voer voor ``build_changes``.

    De edit-services muteren de regel in place, dus een voor/na-vergelijking bestaat alleen
    als de caller vóór de mutatie een momentopname maakt. De waarden blijven ruw (Decimal,
    bool, een ``Ingredient``); ``core.services.activity_log.build_changes`` maakt er strings
    van en houdt alleen de echt gewijzigde velden over. Een ``Ingredient`` wordt daardoor
    zijn naam, niet zijn id: een audit-regel moet leesbaar zijn.
    """
    return {veld: getattr(regel, veld) for veld in velden}


def bereken_netto(
    hoeveelheid: Decimal | None,
    inhoud_per_stuk: Decimal | None,
    inhoud_eenheid: str,
    stuks_per_colli: Decimal | None = None,
    *,
    regel_eenheid: str = "",
) -> Decimal | None:
    """Het canonieke nettogewicht in grammen, of ``None`` als niet-meetbaar.

    Waarheids-contract:
    - staat het aantal op de bon zelf al in een gewichtseenheid (``regel_eenheid`` = kg/g,
      zoals Landgoud factureert: "250 kg | Lennox bloem in 10 x 25 kg zak"), dan **is dat
      het netto**. Stuks per colli en inhoud per stuk beschrijven dan alleen de verpakking
      en vermenigvuldigen niets: 250 x 10 x 25 zou 62.500 kg geven, en dat stond op
      18 november 2026 bevestigd in een echte massabalans;
    - lege eenheid -> ``None`` (puur-stuks; nooit ``to_grams("")`` dat naar grammen
      zou terugvallen);
    - niet-massa eenheid (stuks/doos) -> ``None`` (geen verzonnen gewicht);
    - gewichtseenheid (kg/g/l/ml) **zonder** positief getal -> ``ValueError`` (incoherente
      halve staat);
    - gewichtseenheid + positief getal: ``hoeveelheid x stuks_per_colli x inhoud_per_stuk``
      in grammen; ontbreekt de pakbon-hoeveelheid -> ``None`` (niets te vermenigvuldigen);
    - ``stuks_per_colli`` leeg of <= 0 rekent als **1**, nooit als 0: een bon die dat
      niveau niet vermeldt levert hetzelfde netto als voorheen, en een 0 mag een levering
      nooit stil op nul zetten. 10 doos x 6 x 1 l = 60000 g.
    """
    bon_eenheid = (regel_eenheid or "").strip()
    if bon_eenheid and to_grams(Decimal("1"), bon_eenheid).grams is not None:
        if hoeveelheid is None or hoeveelheid <= 0:
            return None
        bon_g = to_grams(hoeveelheid, bon_eenheid).grams
        return bon_g.quantize(Decimal("0.001")) if bon_g is not None else None
    eenheid = (inhoud_eenheid or "").strip()
    if not eenheid:
        return None
    per_stuk_g = to_grams(inhoud_per_stuk, eenheid).grams
    is_gewichtseenheid = to_grams(Decimal("1"), eenheid).grams is not None
    if is_gewichtseenheid and per_stuk_g is None:
        raise ValueError(_("Vul een inhoud per stuk in bij een gewichtseenheid."))
    if per_stuk_g is None:
        return None
    if hoeveelheid is None or hoeveelheid <= 0:
        return None
    stuks = stuks_per_colli if stuks_per_colli and stuks_per_colli > 0 else Decimal("1")
    return (hoeveelheid * stuks * per_stuk_g).quantize(Decimal("0.001"))


def set_regel_inhoud(
    regel: Leveringsregel,
    *,
    inhoud_per_stuk: Decimal | None,
    inhoud_eenheid: str,
    inkoopprijs: Decimal | None,
    prijs_soort: str,
    stuks_per_colli: Decimal | None,
    prijs_incl_btw: bool = False,
    hercontroleren: bool = True,
) -> None:
    """Sla inhoud-per-stuk + prijs op de regel op en (her)bereken ``netto_gewicht_g``.

    Waarheids-contract: óf alle velden worden coherent in één ``save`` gezet, óf er wordt
    niets gemuteerd. ``bereken_netto`` rekent eerst (en kan ``ValueError`` gooien bij een
    gewichtseenheid zonder getal) vóórdat een veld wordt aangeraakt - geen halve staat.
    ``prijs_incl_btw`` legt vast of de prijs incl. of excl. btw is (pakbon = doorgaans excl).

    ``stuks_per_colli`` is **verplicht**, zonder default. Deze functie schrijft alle
    prijs- en inhoud-velden in één keer, dus een vergeten parameter zou het middelste
    niveau stil op ``None`` zetten: 10 doos x 6 pakken x 1 liter wordt dan 10 liter in
    plaats van 60, en dat telt als bevestigd gewicht mee in de massabalans. Door het
    verplicht te maken moet elke aanroeper zeggen wat hij bedoelt (de gelezen waarde
    doorgeven, of bewust wissen) en vangt mypy de volgende vergeten plek.

    ``hercontroleren=False`` slaat de rekencontrole over. Dat is voor een caller die zelf een
    hele bon afwerkt (``apply_matches`` zet de geleerde inhoud van tien regels voor) en daarna
    één keer controleert; anders zou de bon tien keer achter elkaar nagerekend worden.
    """
    # audit: geen gebruikersactie - geroepen vanuit de inhoud-view, die zelf logt.
    netto = bereken_netto(
        regel.hoeveelheid,
        inhoud_per_stuk,
        inhoud_eenheid,
        stuks_per_colli,
        regel_eenheid=regel.eenheid,
    )
    regel.stuks_per_colli = stuks_per_colli
    regel.inhoud_per_stuk = inhoud_per_stuk
    regel.inhoud_eenheid = (inhoud_eenheid or "").strip()
    regel.inkoopprijs = inkoopprijs
    regel.prijs_soort = prijs_soort or ""
    regel.prijs_incl_btw = bool(prijs_incl_btw)
    regel.netto_gewicht_g = netto
    regel.save(
        update_fields=[
            "stuks_per_colli",
            "inhoud_per_stuk",
            "inhoud_eenheid",
            "inkoopprijs",
            "prijs_soort",
            "prijs_incl_btw",
            "netto_gewicht_g",
        ]
    )
    if hercontroleren:
        hercontroleer(regel)


def set_regel_bio(regel: Leveringsregel, *, is_organic: bool) -> None:
    """Zet de bio-status van een geleverde regel (de bakker bevestigt; bv. Demeter).

    Waarheids-contract: zet alleen ``is_organic`` op de regel (1 veld, geen netto-herberekening);
    het leren op de alias gebeurt door de view via ``learn_inhoud``, net als bij de inhoud.
    """
    # audit: geen gebruikersactie - geroepen vanuit de bio-toggle-view, die zelf logt.
    regel.is_organic = is_organic
    regel.save(update_fields=["is_organic"])


def set_regel_soort(regel: Leveringsregel, *, regel_soort: str) -> None:
    """Markeer een regel als product, kosten, emballage of niet-geleverd.

    Het model classificeert, de bakker corrigeert: een rolcontainer die als product binnenkwam
    hoort niet in de koppellijst, en een product dat als kosten werd gelezen moet juist wél
    gekoppeld worden. Fail-closed vangnet (ADR-0002 regel 2): een onbekende soort of een
    levering die niet meer in concept staat levert ``ValueError``, ook al ving de serializer
    dat al af. Na het zetten rekent de bon opnieuw na, want de som verandert mee.
    """
    # audit: geen gebruikersactie - geroepen vanuit de soort-view, die zelf logt.
    if regel_soort not in RegelSoort.values:
        raise ValueError("Onbekende regelsoort.")
    if regel.levering.status != LeveringStatus.CONCEPT:
        raise ValueError("Alleen concept-leveringen kunnen worden aangepast.")
    regel.regel_soort = regel_soort
    regel.save(update_fields=["regel_soort"])
    hercontroleer(regel)


def corrigeer_regel(
    regel: Leveringsregel,
    *,
    ruwe_naam: str,
    hoeveelheid: Decimal | None,
    eenheid: str,
) -> None:
    """Corrigeer AI-gelezen naam/aantal/eenheid en herbereken het bevestigde netto.

    De inhoud-per-stuk blijft staan; alleen de pakbon-zijde wordt gecorrigeerd. Daardoor
    verandert ``12 stuks x 25 kg`` direct naar ``10 stuks x 25 kg`` als de bakker het
    aantal verbetert.
    """
    # audit: geen gebruikersactie - geroepen vanuit de correctie-view, die zelf logt.
    netto = bereken_netto(
        hoeveelheid,
        regel.inhoud_per_stuk,
        regel.inhoud_eenheid,
        regel.stuks_per_colli,
        regel_eenheid=eenheid,
    )
    regel.ruwe_naam = ruwe_naam.strip()
    regel.hoeveelheid = hoeveelheid
    regel.eenheid = (eenheid or "").strip()
    regel.netto_gewicht_g = netto
    regel.save(update_fields=["ruwe_naam", "hoeveelheid", "eenheid", "netto_gewicht_g"])
    hercontroleer(regel)


def verwijder_regel(regel: Leveringsregel) -> None:
    """Verwijder een fout of dubbel gelezen pakbonregel en reken de bon opnieuw na."""
    # audit: geen gebruikersactie - geroepen vanuit de verwijder-view, die zelf logt.
    levering = regel.levering
    regel.delete()
    controleer_levering(levering)


def learn_inhoud(regel: Leveringsregel) -> None:
    """Onthoud de bevestigde inhoud-per-stuk + bio-status op de leverancier-alias (zuster van ``learn_alias``).

    Doet niets als de regel geen ingredient of de levering geen leverancier heeft (de
    alias-sleutel is leverancier + genormaliseerde naam). Net als ``learn_alias`` wint de
    laatste bevestiging: ``update_or_create`` zet ingredient + inhoud-per-stuk + bio samen.
    """
    # audit: geen gebruikersactie - geroepen vanuit de inhoud-view, die zelf logt.
    levering = regel.levering
    if not regel.ingredient_id or not levering.supplier_id:
        return
    # Canonieke sleutel, consistent met ``learn_alias`` (C4): zo leren koppel en inhoud op
    # dezelfde alias-rij i.p.v. twee rijen voor hetzelfde product.
    sleutel = canonieke_sleutel(regel.ruwe_naam)
    if not sleutel:
        return
    defaults: dict[str, Any] = {
        "ingredient_id": regel.ingredient_id,
        "is_organic": regel.is_organic,
    }
    in_maat = bool(regel.eenheid) and to_grams(Decimal("1"), regel.eenheid).grams is not None
    if not in_maat or regel.inhoud_per_stuk is not None:
        # Een regel in kilo's zonder zakinhoud zegt niets over de zak en wist dus niets.
        defaults["inhoud_per_stuk"] = regel.inhoud_per_stuk
        defaults["inhoud_eenheid"] = regel.inhoud_eenheid
    SupplierIngredientAlias.objects.update_or_create(
        supplier_id=levering.supplier_id, ruwe_naam_norm=sleutel, defaults=defaults
    )


def regel_klopt(
    regel: Leveringsregel,
    *,
    ingredient: Ingredient,
    is_organic: bool,
    inhoud_per_stuk: Decimal | None,
    inhoud_eenheid: str,
) -> None:
    """'Regel klopt': bevestig een regel in één keer en leer alles samen.

    Zet ingredient + bio, en bij een stuks-regel (niet-massa) met inhoud-per-stuk ook de
    inhoud + ``netto_gewicht_g`` (zelfde reken-bron als de inhoud-buitendeur). Leert daarna
    ingredient + inhoud + bio samen op de leverancier-alias, zodat dezelfde regel de
    volgende keer vrijwel klaarstaat. Atomisch: alles samen of niets.
    """
    # audit: geen gebruikersactie - geroepen vanuit de regel-klopt-view, die zelf logt.
    with transaction.atomic():
        regel.ingredient = ingredient
        regel.is_organic = is_organic
        regel.save(update_fields=["ingredient", "is_organic"])
        eenheid_is_massa = (
            bool(regel.eenheid) and to_grams(Decimal("1"), regel.eenheid).grams is not None
        )
        if not eenheid_is_massa and inhoud_per_stuk is not None:
            set_regel_inhoud(
                regel,
                inhoud_per_stuk=inhoud_per_stuk,
                inhoud_eenheid=inhoud_eenheid or "g",
                inkoopprijs=regel.inkoopprijs,
                prijs_soort=regel.prijs_soort,
                stuks_per_colli=regel.stuks_per_colli,
                prijs_incl_btw=regel.prijs_incl_btw,
            )
        learn_inhoud(regel)
    hercontroleer(regel)
