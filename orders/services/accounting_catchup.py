"""Inhaalrun: gemiste omzet alsnog een thuis geven, na een proefstand.

``build_plan`` stelt alleen vast wat er zou gebeuren; ``execute`` voert precies
dat plan uit, via de bestaande wegen: de afrekenkeuze, de dagomzet van die dag
(die samenvoegt of een plus-correctie maakt) en ``sync_or_queue_invoice``. De
dagomzet gaat met de nachtrun naar het boekhoudpakket. Een factuur gaat er bij
de frequentie "direct na elke factuur" meteen heen, anders met de eerstvolgende
ronde.
Zie docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice, NoRevenueReason, Order


@dataclass
class CatchupPlan:
    """Wat de inhaalrun gaat doen. Alleen gegevens; er is nog niets gewijzigd."""

    since: date
    until: date
    cash: list[Order] = field(default_factory=list)
    no_revenue: list[Order] = field(default_factory=list)
    # Per dag de bestellingen die in de dagomzet van die dag komen.
    days: dict[date, list[Order]] = field(default_factory=dict)
    invoices: list[Invoice] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (self.cash or self.no_revenue or self.days or self.invoices)


def _day(order: Order) -> date | None:
    return timezone.localtime(order.completed_at).date() if order.completed_at else None


def _listed(tenant: Tenant, numbers: list[str], plan: CatchupPlan, what: str) -> list[Order]:
    """De bestellingen uit een meegegeven lijst die nog een afrekenkeuze nodig hebben."""
    from orders.models import Order
    from orders.services.order_settlement import can_waive_on_account, needs_settlement

    found = []
    for number in numbers:
        order = Order.objects.filter(tenant=tenant, order_number=number).first()
        day = _day(order) if order else None
        if order is None:
            plan.refused.append(f"{number}: bestaat niet bij deze bakkerij")
        elif order.status != "completed" or day is None or not plan.since <= day <= plan.until:
            plan.refused.append(f"{number}: niet afgerond binnen de periode ({what})")
        elif not needs_settlement(order) and not (
            what == "geen omzet" and can_waive_on_account(order)
        ):
            plan.refused.append(f"{number}: heeft al een afrekening ({what})")
        else:
            found.append(order)
    return found


def build_plan(
    tenant: Tenant,
    since: date,
    until: date,
    *,
    cash_numbers: list[str] | None = None,
    no_revenue_numbers: list[str] | None = None,
) -> CatchupPlan:
    """Stel vast wat de inhaalrun zou doen. Wijzigt niets."""
    from orders.services.accounting_home_check import invoices_not_booked, paid_without_home
    from orders.services.daily_revenue import orders_for_day

    plan = CatchupPlan(since=since, until=until)
    plan.cash = _listed(tenant, cash_numbers or [], plan, "contant")
    cash_ids = {o.pk for o in plan.cash}
    plan.no_revenue = [
        o
        for o in _listed(tenant, no_revenue_numbers or [], plan, "geen omzet")
        if o.pk not in cash_ids
    ]

    # De dagen met een betaalde bestelling zonder thuis, plus die van de contante lijst.
    # Per dag komt alles mee wat de dagomzet van die dag nog mist: dat is wat
    # ``generate_daily_revenue`` voor die dag boekt.
    days = {_day(o) for o in paid_without_home(tenant, since, until)} | {_day(o) for o in plan.cash}
    for day in sorted(d for d in days if d is not None):
        orders = list(orders_for_day(tenant, day)) + [o for o in plan.cash if _day(o) == day]
        if orders:
            plan.days[day] = orders

    # Betaalde facturen die nooit klaargezet zijn. Staat de bestelling ook nog in
    # een dagomzet, dan zou boeken de omzet verdubbelen: die blijft liggen.
    for invoice in invoices_not_booked(tenant, since, until).filter(
        is_paid=True, accounting_sync_status="skipped"
    ):
        if invoice.orders.filter(daily_revenue__isnull=False).exists():
            plan.refused.append(
                f"factuur {invoice.invoice_number}: bestelling staat ook in een dagomzet"
            )
        else:
            plan.invoices.append(invoice)
    return plan


def execute(
    tenant: Tenant,
    plan: CatchupPlan,
    *,
    actor: Any = None,
    reason: NoRevenueReason | None = None,
    note: str = "",
) -> dict[str, int]:
    """Voer het plan uit. Een tweede run vindt niets meer en boekt dus niets dubbel."""
    from orders.services import order_settlement as settlement
    from orders.services.accounting_sync import sync_or_queue_invoice
    from orders.services.daily_revenue import generate_daily_revenue

    for order in plan.cash:
        settlement.settle(order, settlement.CHOICE_CASH, actor=actor)
    for order in plan.no_revenue:
        # De toelichting komt bij de bestelling te staan, naast de reden.
        settlement.settle(
            order, settlement.CHOICE_NO_REVENUE, actor=actor, reason=reason, note=note
        )
    revenues = 0
    for day in plan.days:
        revenues += len(generate_daily_revenue(tenant, day))
    for invoice in plan.invoices:
        sync_or_queue_invoice(invoice)

    result = {
        "contant": len(plan.cash),
        "geen_omzet": len(plan.no_revenue),
        "dagen": len(plan.days),
        "dagomzetten": revenues,
        "facturen": len(plan.invoices),
    }
    log_activity(
        tenant=tenant,
        actor=actor,
        action="accounting_catchup_executed",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Inhaalrun {plan.since} t/m {plan.until}",
        changes=result,
    )
    return result
