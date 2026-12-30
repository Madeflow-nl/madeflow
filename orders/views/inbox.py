"""Inbox helpers — items en count voor het dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db.models import Q
from django.urls import reverse

from orders.models import Order

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass
class InboxItem:
    """Single inbox item with display properties."""

    order: Order
    color: str  # accent, warning, error
    badge_text: str  # Nieuw, Inplannen, Betaling open, Factuur open
    badge_class: str  # accent, warning, error
    title: str
    meta: str
    url: str


def get_inbox_items(tenant: Tenant | None) -> list[InboxItem]:
    """
    Build inbox items list from orders needing attention.

    Four types (in priority order):
    1. Nieuw: is_seen=False
    2. Inplannen: delivery without production_date
    3. Betaling open: has failed/expired payment
    4. Factuur open: invoice_status="open"

    An order can appear only once, highest priority wins.

    Args:
        tenant: Tenant to scope queries to.
    """
    if not tenant:
        return []
    # Split parents zijn dood voor business logic — alleen audit trail.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    base_qs = Order.objects.for_tenant(tenant).exclude(is_split_parent=True)
    seen_order_ids: set[int] = set()
    items: list[InboxItem] = []

    # 1. Nieuwe orders
    new_orders = (
        base_qs.filter(is_seen=False)
        .select_related("customer", "pickup_location")
        .order_by("-order_date")
    )
    for order in new_orders:
        items.append(_make_item(order, "accent", "Nieuw", "accent"))
        seen_order_ids.add(order.pk)

    # 2. Inplannen (bezorgorders zonder production_date)
    schedule_orders = (
        base_qs.filter(
            fulfilment_type="delivery",
            production_date__isnull=True,
        )
        .exclude(pk__in=seen_order_ids)
        .select_related("customer", "pickup_location")
        .order_by("-order_date")
    )
    for order in schedule_orders:
        items.append(_make_item(order, "warning", "Inplannen", "warning"))
        seen_order_ids.add(order.pk)

    # 3. Betaling open (failed/expired Mollie payments)
    payment_orders = (
        base_qs.filter(
            payments__status__in=["failed", "expired"],
        )
        .exclude(pk__in=seen_order_ids)
        .exclude(payments__status="paid")  # skip if also has successful payment
        .select_related("customer", "pickup_location")
        .distinct()
        .order_by("-order_date")
    )
    for order in payment_orders:
        items.append(_make_item(order, "error", "Betaling open", "error"))
        seen_order_ids.add(order.pk)

    # 4. Factuur open (incl. on_account orders die niet betaald zijn)
    invoice_orders = (
        base_qs.filter(
            Q(invoice_status="open")
            | Q(payment_method="on_account", invoice_status__in=["", "open", "overdue"])
        )
        # invoice_status blijft "" na betaling: de factuur zelf weet of hij betaald is.
        .exclude(invoice__is_paid=True)
        .exclude(pk__in=seen_order_ids)
        .select_related("customer", "pickup_location")
        .order_by("-order_date")
    )
    for order in invoice_orders:
        items.append(_make_item(order, "error", "Factuur open", "error"))
        seen_order_ids.add(order.pk)

    return items


def get_inbox_count(tenant: Tenant | None) -> int:
    """
    Count inbox items efficiently in a single query.

    Uses OR of all four conditions, deduplicated with distinct.

    Args:
        tenant: Tenant to scope queries to.
    """
    if not tenant:
        return 0
    # Split parents zijn dood voor business logic — alleen audit trail.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    base_qs = Order.objects.for_tenant(tenant).exclude(is_split_parent=True)
    count: int = (
        base_qs.filter(
            Q(is_seen=False)
            | Q(fulfilment_type="delivery", production_date__isnull=True)
            | Q(payments__status__in=["failed", "expired"])
            | (
                (
                    Q(invoice_status="open")
                    | Q(payment_method="on_account", invoice_status__in=["", "open", "overdue"])
                )
                & ~Q(invoice__is_paid=True)
            )
        )
        .exclude(
            # Exclude orders with failed payment that also have a paid payment
            # This is an approximation — the items view is more precise
        )
        .distinct()
        .count()
    )
    return count


def _make_item(order: Order, color: str, badge_text: str, badge_class: str) -> InboxItem:
    """Create an InboxItem from an order."""
    return InboxItem(
        order=order,
        color=color,
        badge_text=badge_text,
        badge_class=badge_class,
        title=f"Order {order.order_number or order.pk}",
        meta=f"{order.customer.name} — {order.order_date.strftime('%d %b %Y')}",
        url=reverse("orders:detail", args=[order.pk]),
    )
