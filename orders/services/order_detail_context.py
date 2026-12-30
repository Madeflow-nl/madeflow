"""Status- en betaalcontext voor een reeds tenant-gescopete orderdetail."""

from __future__ import annotations

from typing import Any

from core.constants import ORDER_STATUS_PROCESSING, READY_STATUSES
from core.models import Tenant
from orders.models import Order, PickupLocation, SplitOperationLog
from orders.services.order_status import TRANSITIONS
from orders.services.slot_display import build_slot_options
from orders.services.status_track import build_status_track
from orders.services.verschil_terugstorten import verschil_context
from payments.models import Payment
from payments.refund_totals import refund_summary


def is_status_revert(old_status: str, new_status: str) -> bool:
    """True als dit een reverse ready_* -> processing is (status terugzetten).

    Eén bron van waarheid voor de context-opbouw (knop tonen, processing uit de
    forward-keuzes filteren) en de view-afhandeling (reden doorgeven, success-
    message, demo-capture overslaan).
    """
    return old_status in READY_STATUSES and new_status == ORDER_STATUS_PROCESSING


def _find_paid_payments(order: Order) -> tuple[Payment | None, Payment | None]:
    """(paid Mollie-payment, paid BTCPay-payment) uit de geprefetchte payments.

    Twee aparte resultaten: aan de Mollie-payment hangt de refund-flow, de
    BTCPay-payment voedt alleen het "Betaald via Bitcoin"-blok (refunds v1
    handmatig). Geen extra queries: leest ``order.payments.all()`` (prefetch).
    """
    mollie = next(
        (p for p in order.payments.all() if p.status == "paid" and p.mollie_payment_id),
        None,
    )
    btcpay = next(
        (p for p in order.payments.all() if p.status == "paid" and p.btcpay_invoice_id),
        None,
    )
    return mollie, btcpay


def build_order_detail_status(order: Order, *, update_status_url: str) -> dict[str, Any]:
    """Gebruik geladen payments/logs en de bestaande status- en refundregels.

    De caller laadt payments__refunds en status_logs via order_detail_queryset.
    refund_summary behoudt zijn eigen bestaande credit-refund-query.
    """
    raw_transitions = TRANSITIONS.get(order.status, [])
    statuses = [status for status in raw_transitions if status != "cancelled"]
    if order.shipping_method:
        # Post gaat op onderweg via de verzendkaart, niet via de statuskeuze.
        statuses = [
            status for status in statuses if status not in ("ready_shipping", "ready_pickup")
        ]
    paid_payment, paid_btcpay_payment = _find_paid_payments(order)
    return {
        "statuses": statuses,
        "can_cancel": "cancelled" in raw_transitions,
        "can_revert": is_status_revert(order.status, ORDER_STATUS_PROCESSING),
        "status_track": build_status_track(order, update_status_url),
        "paid_payment": paid_payment,
        "paid_btcpay_payment": paid_btcpay_payment,
        "refund_state": refund_summary(order),
        "verschil": verschil_context(order),
    }


def _require_detail_tenant(tenant: Tenant, order: Order) -> None:
    if order.tenant_id != tenant.pk:
        raise ValueError("Order hoort niet bij deze tenant.")


def load_order_detail_logs(*, tenant: Tenant, order: Order) -> dict[str, Any]:
    """Splitlog-queryset blijft lazy; laatste fout en mailstatus worden geladen."""
    from notifications.models import FailedOutboundEmail
    from notifications.webhook_service import get_delivery_status_for_order

    _require_detail_tenant(tenant, order)
    split_logs = (
        SplitOperationLog.objects.filter(parent_order=order)
        .select_related("actor")
        .order_by("-created_at")[:5]
    )
    latest_failed_log = (
        SplitOperationLog.objects.filter(
            parent_order=order, status__in=["FAILED", "SUCCESS_WITH_WARNINGS"]
        )
        .order_by("-created_at")
        .first()
    )
    email_delivery_logs = get_delivery_status_for_order(order.pk)
    dead_letter_emails = list(
        FailedOutboundEmail.objects.for_tenant(tenant).filter(
            resolved_at__isnull=True, context_ids__order_id=order.pk
        )
    )
    return {
        "split_logs": split_logs,
        "latest_failed_log": latest_failed_log,
        "email_delivery_logs": email_delivery_logs,
        "dead_letter_emails": dead_letter_emails,
    }


def load_order_detail_pickup(*, tenant: Tenant, order: Order) -> dict[str, Any]:
    """Locaties blijven lazy; alleen geschikte afhaalorders laden slotopties."""
    _require_detail_tenant(tenant, order)
    locations = PickupLocation.objects.filter(tenant=tenant, is_active=True).order_by("name")
    slot_options: list[dict[str, Any]] = []
    if (
        tenant.time_slots_enabled
        and order.fulfilment_type not in ("delivery", "counter")
        and order.pickup_location is not None
        and order.pickup_date
    ):
        slot_options = build_slot_options(
            tenant, order.pickup_location, order.pickup_date, order.pickup_time_start
        )
    return {"pickup_locations": locations, "slot_options": slot_options}


def load_order_detail_split(*, tenant: Tenant, order: Order) -> dict[str, int | None]:
    """DEEL X van Y volgens de vaste id-volgorde van de splitkinderen."""
    _require_detail_tenant(tenant, order)
    index: int | None = None
    total: int | None = None
    if order.split_parent:
        siblings = list(order.split_parent.split_children.filter(tenant=tenant).order_by("id"))
        total = len(siblings)
        for position, sibling in enumerate(siblings, start=1):
            if sibling.pk == order.pk:
                index = position
                break
    return {"child_split_index": index, "child_split_total": total}
