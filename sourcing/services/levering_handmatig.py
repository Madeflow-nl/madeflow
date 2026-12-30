"""Een levering met de hand invoeren, zonder pakbon.

Graanbroeders en Landgoud geven geen pakbon mee, ook niet per mail. Zonder deze weg
bestaat de levering nergens: de upload-voordeur eist een bestand, dus de inkoop van die
leveranciers viel buiten de registratie en daarmee buiten de massabalans.

De bakker is hier zelf de bron, er valt geen AI-lezing te controleren. Een handmatige
levering wordt daarom meteen ``BEVESTIGD`` aangemaakt (alleen bevestigde leveringen tellen
mee in de massabalans) met ``bron=HAND``, zodat bij een SKAL-controle zichtbaar blijft waar
de regels vandaan komen. De prijs blijft leeg: die komt later uit de factuur.

Via de agent-ingang (besluit 2a, ``PLAN_AGENT_INKOOP.md``) is de bron geen bakker maar een
AI-assistent. Dan ontstaat met ``als_concept=True`` een concept dat pas meetelt na
``bevestig_levering`` en dus langs dezelfde grenzen gaat. ``controle_status`` is dan
``geen_prijzen``: er staat bewust geen prijs op, en dat is wat grens 1 toelaat.

Fail-closed: één transactie, en een regel die niet coherent is (onbekend ingredient,
hoeveelheid <= 0, gewichtseenheid zonder getal) laat de hele levering niet ontstaan.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.utils.translation import gettext as _

from core.models import Tenant
from recipes.models import Ingredient
from sourcing.models import (
    BonControleStatus,
    Levering,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
    Supplier,
)
from sourcing.services.leveringsregel_edit import bereken_netto


class HandmatigeLeveringError(ValueError):
    """De invoer levert geen coherente levering op; er is niets opgeslagen."""


@dataclass(frozen=True)
class HandmatigeRegel:
    """Eén ingevoerde regel: welk ingredient, hoeveel, en wat één stuk weegt.

    ``hoeveelheid`` + ``eenheid`` is wat de bakker bij de deur telt ("4 zak").
    ``inhoud_per_stuk`` + ``inhoud_eenheid`` is wat één zak weegt ("25 kg"); samen leveren
    ze het canonieke nettogewicht. Ontbreekt de inhoud, dan blijft netto leeg en rekent de
    massabalans zelf met de eenheid - nooit een gegokt gewicht.
    """

    ingredient_id: int
    hoeveelheid: Decimal
    eenheid: str = ""
    inhoud_per_stuk: Decimal | None = None
    inhoud_eenheid: str = ""


def bepaal_supplier(tenant: Tenant, *, supplier_id: int | None, naam: str) -> Supplier:
    """De leverancier binnen deze tenant: een bestaande op id, of een nieuwe op naam.

    Waarheids-contract: nooit een leverancier van een andere tenant, en nooit een tweede
    record voor een naam die al bestaat (hoofdletter-ongevoelig). Zonder id en zonder naam
    is er geen leverancier en dus geen levering (fail-closed).
    """
    # audit: geen gebruikersactie - onderdeel van het invoeren; de view logt de levering.
    if supplier_id is not None:
        supplier: Supplier | None = Supplier.objects.filter(tenant=tenant, pk=supplier_id).first()
        if supplier is None:
            raise HandmatigeLeveringError(_("Onbekende leverancier."))
        return supplier

    schoon = naam.strip()
    if not schoon:
        raise HandmatigeLeveringError(_("Kies een leverancier of vul een naam in."))
    return supplier_op_naam(tenant, schoon)


def supplier_op_naam(tenant: Tenant, naam: str) -> Supplier:
    """Vind de leverancier met deze naam binnen de tenant, of maak hem aan.

    Hoofdletter-ongevoelig, want "Landgoud" en "LANDGOUD" zijn dezelfde molen. De
    unique-constraint op (tenant, name) is dat niet, dus een exacte lookup zou een tweede
    rij maken en de leveringen van die leverancier over twee stapels verdelen. Gedeeld met
    de factuur-intake en de pakbon-intake, zodat alle wegen bij dezelfde leverancier
    uitkomen.

    Waarheids-contract: van de namen die hoofdletter-ongevoelig gelijk zijn wint de
    **actieve** rij, en bij meerdere actieve de oudste. Zo kiest een nieuwe bon met
    "BD-TOTAAL" de samengevoegde "BD-Totaal" en ontstaat de dubbel niet opnieuw. Zijn alle
    gevonden rijen gedeactiveerd, dan wordt die rij hergebruikt in plaats van een tweede
    aangemaakt: de unique-constraint verbiedt een kopie met dezelfde spelling, en een
    leverancier die weer gaat leveren houdt zo zijn geleerde aliassen. Activeren blijft een
    keuze van de bakker.
    """
    # audit: geen gebruikersactie - onderdeel van invoeren/inlezen; de view logt.
    schoon = naam.strip()
    kandidaten = Supplier.objects.filter(tenant=tenant, name__iexact=schoon)
    actief: Supplier | None = kandidaten.filter(is_active=True).order_by("created_at").first()
    if actief is not None:
        return actief
    bestaand: Supplier | None = kandidaten.order_by("created_at").first()
    if bestaand is not None:
        return bestaand
    return Supplier.objects.create(tenant=tenant, name=schoon)


def _ingredienten_voor(tenant: Tenant, regels: list[HandmatigeRegel]) -> dict[int, Ingredient]:
    """De actieve ingredienten van deze tenant, op id; ontbreekt er een, dan stopt alles."""
    ids = {regel.ingredient_id for regel in regels}
    gevonden = {
        ingredient.pk: ingredient
        for ingredient in Ingredient.objects.filter(tenant=tenant, pk__in=ids, is_active=True)
    }
    if len(gevonden) != len(ids):
        raise HandmatigeLeveringError(_("Eén van de gekozen ingredienten bestaat niet meer."))
    return gevonden


def _bouw_regel(
    levering: Levering, regel: HandmatigeRegel, ingredient: Ingredient, index: int
) -> Leveringsregel:
    """Bouw één (nog niet opgeslagen) leveringsregel; bio komt uit het ingredient."""
    if regel.hoeveelheid is None or regel.hoeveelheid <= 0:
        raise HandmatigeLeveringError(_("Vul bij elke regel een hoeveelheid groter dan nul in."))
    try:
        netto = bereken_netto(
            regel.hoeveelheid,
            regel.inhoud_per_stuk,
            regel.inhoud_eenheid,
            regel_eenheid=regel.eenheid,
        )
    except ValueError as exc:
        raise HandmatigeLeveringError(str(exc)) from exc
    return Leveringsregel(
        levering=levering,
        ingredient=ingredient,
        ruwe_naam=ingredient.name,
        hoeveelheid=regel.hoeveelheid,
        eenheid=(regel.eenheid or "").strip(),
        is_organic=ingredient.is_organic,
        inhoud_per_stuk=regel.inhoud_per_stuk,
        inhoud_eenheid=(regel.inhoud_eenheid or "").strip(),
        netto_gewicht_g=netto,
        display_order=index,
    )


@transaction.atomic
def maak_handmatige_levering(
    *,
    tenant: Tenant,
    supplier: Supplier,
    leveringsdatum: date,
    regels: list[HandmatigeRegel],
    als_concept: bool = False,
) -> Levering:
    """Sla een zelf ingevoerde levering op en geef hem terug.

    Waarheids-contract: óf de levering staat er compleet met al zijn regels, óf er is
    niets aangemaakt. De regels zijn meteen aan een ingredient gekoppeld, dus er blijft
    geen open taak in de controle-wachtrij achter. Met ``als_concept`` (de agent) telt de
    levering pas mee na ``bevestig_levering``; het scherm laat hem op ``False``.
    """
    # audit: geen gebruikersactie - de view die dit aanroept logt de invoer zelf.
    if not regels:
        raise HandmatigeLeveringError(_("Voeg minstens één regel toe."))
    if supplier.tenant_id != tenant.pk:
        raise HandmatigeLeveringError(_("Onbekende leverancier."))

    ingredienten = _ingredienten_voor(tenant, regels)
    levering = Levering.objects.create(
        tenant=tenant,
        supplier=supplier,
        leveringsdatum=leveringsdatum,
        bron=LeveringBron.HAND,
        status=LeveringStatus.CONCEPT if als_concept else LeveringStatus.BEVESTIGD,
        controle_status=(
            BonControleStatus.GEEN_PRIJZEN if als_concept else BonControleStatus.ONBEKEND
        ),
    )
    Leveringsregel.objects.bulk_create(
        [
            _bouw_regel(levering, regel, ingredienten[regel.ingredient_id], index)
            for index, regel in enumerate(regels)
        ]
    )
    return levering
