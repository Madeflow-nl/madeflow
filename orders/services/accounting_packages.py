"""Waar de boekingen staan, per pakket, plus wat de bakker zelf boekt (COMMIT_6e).

Voor de controlepagina (deel E van de mockup, "Daarna"): per pakket waarin iets geboekt is de
periode en het aantal geboekte dagen en facturen, en apart wat bij het ontkoppelen op "zelf
boeken" kwam (6d). Alleen lezen; telt wat MadeFlow bij het boeken vastlegde
(``accounting_provider`` met status ``synced``), niets uit het pakket zelf.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Max, Min, QuerySet

from orders.models import AccountingConfig, DailyRevenue, Invoice
from orders.services.accounting_disconnect import PendingItem, payment_items
from orders.services.accounting_scope import SELF_BOOKED

if TYPE_CHECKING:
    from core.models import Tenant

SYNCED = "synced"
# Zoveel "zelf boeken" bij naam op de pagina; de rest als "en nog N".
LISTED = 20

_LABELS = dict(AccountingConfig.PROVIDER_CHOICES)


@dataclass
class PackageBlock:
    """Eén pakket waarin MadeFlow iets geboekt heeft."""

    provider: str
    label: str
    first: date
    last: date
    days: int = 0
    invoices: int = 0
    coupled: bool = False
    checks: bool = False  # controleert MadeFlow dit pakket elke nacht?


@dataclass
class PackageOverview:
    packages: list[PackageBlock] = field(default_factory=list)
    self_booked: list[PendingItem] = field(default_factory=list)

    @property
    def any(self) -> bool:
        return bool(self.packages or self.self_booked)

    @property
    def listed(self) -> list[PendingItem]:
        return self.self_booked[:LISTED]

    @property
    def more(self) -> int:
        return max(0, len(self.self_booked) - LISTED)


def _booked(
    tenant: Tenant, model: type[DailyRevenue] | type[Invoice], datefield: str
) -> dict[str, dict[str, Any]]:
    """Per pakket: aantal, eerste en laatste boekdatum (dagomzet zonder correcties).

    Dagomzet telt dagen, niet rijen: er is een rij per dag per ophaalpunt (6f).
    """
    rows: QuerySet[Any] = model.objects.filter(
        tenant=tenant, accounting_sync_status=SYNCED
    ).exclude(accounting_provider="")
    if model is DailyRevenue:
        rows = rows.filter(is_correction=False)
    count = Count(datefield, distinct=True) if model is DailyRevenue else Count("pk")
    grouped = rows.values("accounting_provider").annotate(
        n=count, first=Min(datefield), last=Max(datefield)
    )
    return {g["accounting_provider"]: g for g in grouped}


def _current_provider(tenant: Tenant) -> str:
    config = AccountingConfig.objects.filter(tenant=tenant, is_active=True).first()
    return config.provider if config else ""


def _checks_nightly(provider: str) -> bool:
    """Leest MadeFlow dit pakket elke nacht terug? Moneybird en Exact wel, SnelStart niet (6f)."""
    from orders.services.providers.registry import _PROVIDERS, uses_contract

    # Zonder afspraak (ADR-0022) is het Moneybird, dat de nachtelijke drift-controle heeft.
    return not uses_contract(provider) or _PROVIDERS[provider].capabilities.read_back


def _packages(tenant: Tenant) -> list[PackageBlock]:
    days = _booked(tenant, DailyRevenue, "date")
    invoices = _booked(tenant, Invoice, "invoice_date")
    current = _current_provider(tenant)
    blocks: list[PackageBlock] = []
    for provider in set(days) | set(invoices):
        parts = [g for g in (days.get(provider), invoices.get(provider)) if g]
        blocks.append(
            PackageBlock(
                provider=provider,
                label=_LABELS.get(provider, provider),
                first=min(g["first"] for g in parts),
                last=max(g["last"] for g in parts),
                days=days[provider]["n"] if provider in days else 0,
                invoices=invoices[provider]["n"] if provider in invoices else 0,
                coupled=provider == current,
                checks=_checks_nightly(provider),
            )
        )
    return sorted(blocks, key=lambda b: (b.first, b.provider))


def _self_booked(tenant: Tenant) -> list[PendingItem]:
    items = [
        PendingItem("invoice", inv.invoice_date, inv.invoice_number)
        for inv in Invoice.objects.filter(tenant=tenant, accounting_sync_status=SELF_BOOKED)
    ]
    items += [
        PendingItem("correction" if row.is_correction else "day", row.date)
        for row in DailyRevenue.objects.filter(tenant=tenant, accounting_sync_status=SELF_BOOKED)
    ]
    items += payment_items(tenant, (SELF_BOOKED,))  # betalingen ook (koude blik 6k, 3a)
    return sorted(items, key=lambda item: (item.day, item.kind != "invoice", item.number))


def package_overview(tenant: Tenant) -> PackageOverview:
    """Per pakket wat er geboekt is, en wat de bakker zelf boekt. Alleen lezen."""
    return PackageOverview(packages=_packages(tenant), self_booked=_self_booked(tenant))
