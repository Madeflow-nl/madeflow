"""Customer invoice flows: preview en draft-generatie voor on-account orders."""

from __future__ import annotations

from datetime import date

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CustomerAccount
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Order
from orders.services.invoice_schedule import calculate_next_invoice_date
from orders.services.invoice_service import create_invoice_for_orders

from ..models import Customer


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_GET
def customer_invoice_preview(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Preview outstanding orders for a customer that can be invoiced."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    orders = (
        Order.objects.filter(
            customer=customer,
            tenant=tenant,
            status="completed",
            payment_method="on_account",
            invoice__isnull=True,
        )
        .order_by("pickup_date")
        .values("order_number", "pickup_date", "total")
    )

    order_list = [
        {
            "order_number": o["order_number"],
            "date": o["pickup_date"].isoformat() if o["pickup_date"] else "",
            "total": f"{o['total'] or 0:.2f}",
        }
        for o in orders
    ]
    total_amount = sum(o["total"] or 0 for o in orders)

    return JsonResponse(
        {
            "customer_name": customer.name,
            "order_count": len(order_list),
            "orders": order_list,
            "total_amount": f"{total_amount:.2f}",
            "has_orders": len(order_list) > 0,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_POST
def customer_generate_invoice(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Generate a draft invoice for all outstanding on-account orders of a customer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)

    orders = Order.objects.filter(
        customer=customer,
        tenant=tenant,
        status="completed",
        payment_method="on_account",
        invoice__isnull=True,
    ).order_by("pickup_date")

    order_list = list(orders)
    if not order_list:
        return JsonResponse({"error": _("Geen openstaande bestellingen")}, status=400)

    invoice = create_invoice_for_orders(order_list, tenant)

    # Update account scheduling
    account = CustomerAccount.objects.filter(customer=customer, tenant=tenant).first()
    if account:
        account.last_invoiced_at = timezone.now()
        if account.invoice_frequency != "manual":
            account.next_invoice_date = calculate_next_invoice_date(
                account.invoice_frequency,
                tenant.invoice_day_of_week,
                from_date=date.today(),
            )
        account.save(update_fields=["last_invoiced_at", "next_invoice_date", "updated_at"])

    invoice_url = f"/orders/facturen/{invoice.pk}/"
    return JsonResponse({"invoice_id": invoice.pk, "invoice_url": invoice_url})
