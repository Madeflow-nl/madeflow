"""QuickView panel — AJAX endpoint for order summary slide-in."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext as _

from core.mixins import role_required
from core.models import TenantStaff
from integrations.services.zending_label import zending_blok
from orders.models import Order
from orders.services.slot_display import build_slot_lookup


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def order_quickview(request: HttpRequest, pk: int) -> HttpResponse:
    """Return HTML partial for QuickView panel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(
        Order.objects.for_tenant(tenant)
        .select_related("customer", "pickup_location", "schedule_link__schedule")
        .prefetch_related("lines__product__parent", "status_logs"),
        pk=pk,
    )
    from notifications.webhook_service import get_delivery_status_for_order

    status_logs = order.status_logs.order_by("-created_at")[:4]
    lines = list(order.lines.all())
    total_items: int = sum(line.quantity for line in lines)
    display_total = (
        sum(line.display_total_incl_vat for line in lines) if lines else order.total_incl_vat
    )
    email_delivery_logs = get_delivery_status_for_order(order.pk)

    # Recurring-info (label + tooltip) als deze order uit een schedule komt.
    recurring_label = ""
    schedule_link = getattr(order, "schedule_link", None)
    if schedule_link is not None and schedule_link.schedule_id is not None:
        schedule = schedule_link.schedule
        from recurring_orders.services.schedule_state import schedule_run_label

        freq_labels = {
            "weekly": _("Wekelijks"),
            "biweekly": _("Tweewekelijks"),
            "monthly": _("Maandelijks"),
            "specific_weekdays": _("Specifieke weekdagen"),
            "custom_interval": _("Eigen interval"),
        }
        freq = freq_labels.get(schedule.frequency, schedule.frequency)
        recurring_label = schedule_run_label(schedule, freq)

    context = {
        "order": order,
        "tenant": tenant,
        "slot_lookup": build_slot_lookup(tenant),
        "status_logs": status_logs,
        "total_items": total_items,
        "display_total": display_total,
        "email_delivery_logs": email_delivery_logs,
        "recurring_label": recurring_label,
        # Post: de kaart Verzending (zelfde bron als de orderdetail).
        "zending_blok": zending_blok(tenant, order),
    }
    return render(request, "orders/partials/quickview.html", context)
