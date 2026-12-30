"""
Payment views for Mollie integration.
"""

from collections.abc import Callable
from decimal import Decimal
from functools import wraps
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from customers.models import Customer
from orders.models import Order, OrderCreatedVia
from orders.services.order_create import OrderLineInput, create_order
from payments.forms import MollieWebhookForm
from payments.models import Payment
from payments.payment_target import payment_tenant
from payments.services import PaymentService
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from promotions.services.policy import SatsOrderBitcoinOnly

logger = get_logger(__name__)


def _superuser_required(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """Alleen platform-superusers; gewone medewerkers krijgen 403.

    De betaal-testpagina maakt echte testorders en betalingen op de live Mollie
    van de bakkerij, dus een rol binnen de bakkerij is niet genoeg.
    """

    @wraps(view_func)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        if not request.user.is_superuser:
            raise PermissionDenied("Je hebt geen toegang tot deze pagina.")
        return view_func(request, *args, **kwargs)

    return wrapper


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def create_payment_view(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Start the payment flow for an order.

    Creates a Mollie payment and redirects to the Mollie checkout page.

    Args:
        request: The HTTP request.
        order_id: The ID of the order to pay for.

    Returns:
        Redirect to Mollie checkout URL.
    """
    order = get_object_or_404(Order, pk=order_id, tenant=request.tenant)  # type: ignore[attr-defined]

    # Build URLs
    redirect_url = request.build_absolute_uri(
        reverse("payments:return", kwargs={"order_id": order_id})
    )
    webhook_url = request.build_absolute_uri("/api/payments/webhook/")

    # Create payment via service
    service = PaymentService(tenant=order.tenant)
    try:
        _payment, checkout_url = service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
        )
    except SatsOrderBitcoinOnly as exc:
        # Sats-korting: alleen bitcoin (docs/features/actiecodes.md); terug naar de order.
        messages.error(request, str(exc))
        return redirect("orders:detail", order_id=order.pk)

    return redirect(checkout_url)


def payment_return_view(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Handle customer return from Mollie checkout.

    Shows a simple status page. The actual payment status is updated via webhook.

    Args:
        request: The HTTP request.
        order_id: The ID of the order.

    Returns:
        Rendered return page.
    """
    order = get_object_or_404(Order, pk=order_id, tenant=request.tenant)  # type: ignore[attr-defined]

    return render(
        request,
        "payments/return.html",
        {
            "order": order,
            "order_number": order.order_number,
        },
    )


@csrf_exempt
@require_POST
def webhook_view(request: HttpRequest) -> HttpResponse:
    """
    Handle Mollie webhook callbacks.

    Mollie sends a POST with form-encoded data containing the payment ID.
    We verify the payment status with Mollie API and update our records.

    Always returns 200 OK to prevent Mollie from retrying.

    Args:
        request: The HTTP request from Mollie.

    Returns:
        200 OK response.
    """
    webhook_form = MollieWebhookForm(request.POST)
    if not webhook_form.is_valid():
        logger.warning("Webhook received without payment ID")
        return HttpResponse("OK", status=200)
    mollie_payment_id = webhook_form.cleaned_data["id"]

    logger.info(f"Received webhook for mollie_payment_id={mollie_payment_id}")

    try:
        # Resolve tenant via Payment -> Order -> tenant
        payment = Payment.objects.select_related("order__tenant").get(
            mollie_payment_id=mollie_payment_id
        )
        tenant = payment_tenant(payment)
        service = PaymentService(tenant=tenant)
        service.process_webhook(mollie_payment_id)
    except Payment.DoesNotExist:
        if not _recover_lost_pos_webhook(request, mollie_payment_id):
            logger.warning(
                "webhook_payment_not_found",
                mollie_payment_id=mollie_payment_id,
            )
    except Exception:
        # Log error but always return 200 to prevent Mollie retries
        logger.error(
            f"Error processing webhook for mollie_payment_id={mollie_payment_id}",
            exc_info=True,
        )

    return HttpResponse("OK", status=200)


def _recover_lost_pos_webhook(request: HttpRequest, mollie_payment_id: str) -> bool:
    """Herstel een vooraf gereserveerde POS-intentie na een verloren create-response."""
    tenant = getattr(request, "tenant", None)
    if tenant is None or not mollie_payment_id.startswith("tr_"):
        return False

    from payments.services_terminal_intent import (
        adopt_lost_pos_response,
        has_recent_lost_pos_intent,
    )

    if not has_recent_lost_pos_intent(tenant):
        return False
    try:
        service = PaymentService(tenant=tenant)
        mollie_payment = service.client.payments.get(mollie_payment_id)
        payment = adopt_lost_pos_response(tenant, mollie_payment)
        if payment is None:
            return False
        service.process_webhook(mollie_payment_id, verified_payment=mollie_payment)
    except Exception:  # noqa: BLE001 - webhook blijft informatie en antwoordt altijd 200
        logger.exception(
            "pos_webhook_response_loss_recovery_failed",
            mollie_payment_id=mollie_payment_id,
            tenant_id=tenant.pk,
        )
        return False
    return True


@login_required(login_url="/login/")
@_superuser_required
def payment_test_view(request: HttpRequest) -> HttpResponse:
    """
    Test page for Mollie payment flow.

    GET: Show test page with payment button.
    POST: Create test order and redirect to Mollie checkout.

    Args:
        request: The HTTP request.

    Returns:
        Rendered test page or redirect to Mollie checkout.
    """
    if request.method == "POST":
        # Get or create test customer
        tenant = request.tenant  # type: ignore[attr-defined]
        customer, _ = Customer.objects.get_or_create(
            email="test@mollie.dev",
            tenant=tenant,
            defaults={"name": "Mollie Test"},
        )

        # Get or create VAT category
        vat_category, _ = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )

        # Get or create price category
        price_category, _ = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )

        # Get or create test product
        test_product, _ = Product.objects.get_or_create(
            sku="TEST-MOLLIE-001",
            tenant=tenant,
            defaults={
                "name": "Test betaling",
                "is_active": True,
                "vat_category": vat_category,
                "tenant": tenant,
            },
        )
        # Ensure product has correct vat_category
        if not test_product.vat_category:
            test_product.vat_category = vat_category
            test_product.is_active = True
            test_product.save()

        # Get or create product price (€0.01)
        ProductPrice.objects.get_or_create(
            product=test_product,
            category=price_category,
            defaults={"price": Decimal("0.01")},
        )

        # Create order via service
        order, _token = create_order(
            customer=customer,
            lines=[OrderLineInput(product_id=test_product.pk, quantity=1)],
            fulfilment_type="counter",
            payment_method="mollie",
            price_category_slug="retail",
            tenant=request.tenant,  # type: ignore[attr-defined]
            created_via=OrderCreatedVia.WEBSHOP,
        )

        # Build URLs for Mollie
        redirect_url = request.build_absolute_uri(
            reverse("payments:return", kwargs={"order_id": order.pk})
        )
        webhook_url = request.build_absolute_uri("/api/payments/webhook/")

        # Create payment and redirect to Mollie
        service = PaymentService(tenant=request.tenant)  # type: ignore[attr-defined]
        _payment, checkout_url = service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
        )

        return redirect(checkout_url)

    # GET: Show test page with recent test payments
    tenant = request.tenant  # type: ignore[attr-defined]
    test_payments = Payment.objects.filter(
        order__tenant=tenant,
        order__customer__email="test@mollie.dev",
    ).select_related("order")[:10]

    return render(
        request,
        "payments/test.html",
        {
            "test_payments": test_payments,
        },
    )
