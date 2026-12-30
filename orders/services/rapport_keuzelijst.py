"""Rapport per keuzelijst (ADR-0025 Regel 3, docs/features/keuzelijsten.md).

Eén rapport voor elke lijst: hoe vaak is elke keuze gekozen, de som van de getallen (bij
"Personen" het aantal gasten), de omzet van de bestellingen waarin de lijst beantwoord is, en
die omzet gedeeld door de som (omzet per gast). Er is geen veld "personen": de lijst is het label.

Leest de keuzes uit de momentopname op de bestelregel (``selected_options``), dus met de naam en
het getal van toen. Telt alleen omzet-statussen en nooit een gesplitste ouderbestelling, net als
de andere rapporten. Vaste vier queries, ongeacht de periode.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Sum
from django.db.models.functions import Coalesce

from core.constants import REVENUE_STATUSES
from orders.models import OrderLine
from products.models import Keuzelijst

if TYPE_CHECKING:
    from core.models import Tenant

MAX_DAGEN = 400
CENT = Decimal("0.01")


@dataclass
class KeuzeRij:
    naam: str
    aantal: int = 0
    getal_som: int = 0


@dataclass
class KeuzelijstRapport:
    lijst: str
    rijen: list[KeuzeRij] = field(default_factory=list)
    som_getallen: int = 0
    bestellingen: int = 0
    omzet: Decimal = Decimal("0.00")

    @property
    def omzet_per_eenheid(self) -> Decimal | None:
        """Omzet gedeeld door de som van de getallen; None als er geen getallen zijn."""
        if not self.som_getallen:
            return None
        return (self.omzet / self.som_getallen).quantize(CENT)


def _regels(tenant: Tenant, van: date, tot: date) -> object:
    return OrderLine.objects.filter(
        order__tenant=tenant,
        order__status__in=REVENUE_STATUSES,
        order__order_date__date__range=(van, tot),
    ).exclude(order__is_split_parent=True)


def rapport_keuzelijst(tenant: Tenant, lijst_id: int, van: date, tot: date) -> KeuzelijstRapport:
    """Het rapport voor één lijst van deze zaak; ``Keuzelijst.DoesNotExist`` bij een vreemde lijst.

    De periode is begrensd op ``MAX_DAGEN`` (``ValueError`` daarboven of bij ``van`` na ``tot``).
    """
    # audit: geen gebruikersactie - alleen lezen voor het rapport
    if van > tot or (tot - van) > timedelta(days=MAX_DAGEN):
        raise ValueError("Kies een periode van hoogstens 400 dagen.")
    lijst = Keuzelijst.objects.for_tenant(tenant).get(pk=lijst_id)
    regels = _regels(tenant, van, tot)
    per_keuze: dict[str, KeuzeRij] = defaultdict(lambda: KeuzeRij(naam=""))
    orders: set[int] = set()
    for order_id, aantal_regel, opties in regels.exclude(selected_options=[]).values_list(  # type: ignore[attr-defined]
        "order_id", "quantity", "selected_options"
    ):
        beantwoord = False
        for optie in opties or []:
            if optie.get("lijst_id") != lijst.pk:
                continue
            beantwoord = True
            keer = int(optie.get("aantal") or 1) * int(aantal_regel or 1)
            rij = per_keuze[str(optie.get("name", ""))]
            rij.naam = str(optie.get("name", ""))
            rij.aantal += keer
            if optie.get("getal") is not None:
                rij.getal_som += keer * int(optie["getal"])
        if beantwoord:
            orders.add(order_id)
    som = sum(r.getal_som for r in per_keuze.values())
    omzet = Decimal("0.00")
    if orders:
        totaal = regels.filter(order_id__in=orders).aggregate(  # type: ignore[attr-defined]
            excl=Coalesce(Sum("total_price"), Decimal("0.00")),
            btw=Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        omzet = (Decimal(totaal["excl"]) + Decimal(totaal["btw"])).quantize(CENT)
    return KeuzelijstRapport(
        lijst=lijst.naam,
        rijen=sorted(per_keuze.values(), key=lambda r: (-r.aantal, r.naam)),
        som_getallen=som,
        bestellingen=len(orders),
        omzet=omzet,
    )
