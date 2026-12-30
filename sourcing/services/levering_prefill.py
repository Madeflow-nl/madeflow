"""Voorwerk voor het invoerscherm: welke leveranciers, en wat kwam er vorige keer.

Bij de deur moet het snel: Landgoud levert meestal hetzelfde, dus de vorige levering is
het beste startpunt. Deze service levert alleen leesbare voorstellen; niets hiervan wordt
opgeslagen tot de bakker op opslaan drukt.

Alles tenant-scoped. Regels waarvan het ingredient inmiddels gearchiveerd is vallen weg:
een prefill mag nooit een dood ingredient terugbrengen (zie de archiveer-bug uit augustus).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db.models import F, Max

from core.models import Tenant
from sourcing.models import Levering, LeveringStatus, Supplier

LEVERANCIER_LIMIET = 8


@dataclass(frozen=True)
class PrefillRegel:
    """Eén voorgestelde regel, klaar om als invoerregel te tonen."""

    ingredient_id: int
    naam: str
    hoeveelheid: Decimal | None
    eenheid: str
    inhoud_per_stuk: Decimal | None
    inhoud_eenheid: str


def recente_leveranciers(tenant: Tenant, *, limiet: int = LEVERANCIER_LIMIET) -> list[Supplier]:
    """De actieve leveranciers van deze tenant, de laatst geleverde eerst.

    Waarheids-contract: de volgorde volgt de laatste leveringsdatum, zodat de leverancier
    die net aan de deur stond bovenaan de chips staat. Leveranciers zonder levering komen
    daarna, op naam, want ook een nieuwe leverancier moet te kiezen zijn.
    """
    return list(
        Supplier.objects.filter(tenant=tenant, is_active=True)
        .annotate(laatste=Max("leveringen__leveringsdatum"))
        .order_by(F("laatste").desc(nulls_last=True), "name")[:limiet]
    )


def vorige_levering(tenant: Tenant, supplier: Supplier) -> Levering | None:
    """De laatste bevestigde levering van deze leverancier, of ``None``.

    Alleen bevestigde leveringen: een concept is nog niet gecontroleerd en is dus geen
    goed voorbeeld om blind over te nemen.
    """
    laatste: Levering | None = (
        Levering.objects.for_tenant(tenant)
        .filter(supplier=supplier, status=LeveringStatus.BEVESTIGD)
        .order_by("-leveringsdatum", "-created_at")
        .first()
    )
    return laatste


def prefill_regels(levering: Levering) -> list[PrefillRegel]:
    """De regels van een eerdere levering als voorstel voor een nieuwe.

    Alleen regels met een nog actief ingredient; de rest valt stil weg in plaats van een
    gearchiveerd ingredient terug te halen.
    """
    regels = (
        levering.regels.select_related("ingredient")
        .filter(ingredient__isnull=False, ingredient__is_active=True)
        .order_by("display_order", "pk")
    )
    voorstellen: list[PrefillRegel] = []
    for regel in regels:
        ingredient = regel.ingredient
        if ingredient is None:  # kan niet door de filter, maar nooit een halve regel bouwen
            continue
        voorstellen.append(
            PrefillRegel(
                ingredient_id=ingredient.pk,
                naam=ingredient.name,
                hoeveelheid=regel.hoeveelheid,
                eenheid=regel.eenheid,
                inhoud_per_stuk=regel.inhoud_per_stuk,
                inhoud_eenheid=regel.inhoud_eenheid,
            )
        )
    return voorstellen
