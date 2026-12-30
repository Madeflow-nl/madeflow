"""Markeer-betaald actie voor op-rekening orders."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Order


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def markeer_betaald(request: HttpRequest, order_id: int) -> HttpResponse:
    """Markeer een op-rekening order als betaald."""
    from accounts.services import send_payment_received_on_account

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(
        Order.objects.for_tenant(tenant), pk=order_id, payment_method="on_account"
    )
    order.invoice_status = "paid"
    order.save(update_fields=["invoice_status", "updated_at"])

    send_payment_received_on_account(order)

    messages.success(request, f"Order {order.order_number} gemarkeerd als betaald.")
    return redirect("orders:invoice_list")
