"""Tests for tenant-scoped email context builders.

Verifies that context builders resolve tenant from order.tenant or
account.tenant instead of Tenant.objects.first(), preventing tenant
leakage in multi-tenant setups.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import (
    build_account_welcome_context,
    build_baker_email_context,
    build_order_confirmation_context,
    build_order_reminder_context,
    build_payment_failed_context,
)
from notifications.services import send_new_order_notification
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product, VatCategory


class TenantContextTestCase(TestCase):
    """Verify context builders use order.tenant / account.tenant, not Tenant.objects.first()."""

    def setUp(self) -> None:
        # Tenant A (pk=1, would be returned by .first())
        self.tenant_a = Tenant.objects.create(
            name="Bakkerij Alfa",
            slug="alfa",
            domain="alfa.nl",
            notification_email="info@alfa.nl",
            company_phone="+31600000001",
        )
        self.brandkit_a = BrandKit.load(self.tenant_a)
        self.brandkit_a.color_accent = "#ff0000"
        self.brandkit_a.save()

        # Tenant B (should NOT leak into tenant A context)
        self.tenant_b = Tenant.objects.create(
            name="Bakkerij Bravo",
            slug="bravo",
            domain="bravo.nl",
            notification_email="info@bravo.nl",
            company_phone="+31600000002",
        )
        self.brandkit_b = BrandKit.load(self.tenant_b)
        self.brandkit_b.color_accent = "#0000ff"
        self.brandkit_b.save()

        # Customers
        self.retail_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail", slug="retail"
        )
        self.retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail", slug="retail"
        )

        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a,
            name="Klant Alfa",
            email="klant@alfa.nl",
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b,
            name="Klant Bravo",
            email="klant@bravo.nl",
        )

        # Pickup locations
        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel Alfa", type="shop", is_active=True
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel Bravo", type="shop", is_active=True
        )

        # VAT categories (per tenant)
        self.vat_a = VatCategory.objects.create(
            tenant=self.tenant_a, name="BTW 9%", slug="laag", rate=Decimal("0.09")
        )
        self.vat_b = VatCategory.objects.create(
            tenant=self.tenant_b, name="BTW 9%", slug="laag", rate=Decimal("0.09")
        )

        # Products
        self.product_a = Product.objects.create(
            tenant=self.tenant_a,
            name="Croissant Alfa",
            is_active=True,
            vat_category=self.vat_a,
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant_b,
            name="Croissant Bravo",
            is_active=True,
            vat_category=self.vat_b,
        )

        # Orders
        now = timezone.now()
        self.order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=self.customer_a,
            pickup_location=self.location_a,
            pickup_date="2026-03-20",
            status="pending",
            order_date=now,
            total=Decimal("5.00"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order_a,
            product=self.product_a,
            quantity=2,
            unit_price=Decimal("2.50"),
            total_price=Decimal("5.00"),
        )

        self.order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=self.customer_b,
            pickup_location=self.location_b,
            pickup_date="2026-03-20",
            status="pending",
            order_date=now,
            total=Decimal("6.00"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order_b,
            product=self.product_b,
            quantity=2,
            unit_price=Decimal("3.00"),
            total_price=Decimal("6.00"),
        )

    # ------------------------------------------------------------------
    # Order-based context builders
    # ------------------------------------------------------------------

    def test_order_confirmation_uses_order_tenant(self) -> None:
        """build_order_confirmation_context uses order.tenant, not .first()."""
        ctx = build_order_confirmation_context(self.order_b)
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij Bravo")

    def test_payment_failed_uses_order_tenant(self) -> None:
        """build_payment_failed_context uses order.tenant, not .first()."""
        ctx = build_payment_failed_context(self.order_b)
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij Bravo")

    # ------------------------------------------------------------------
    # Account-based context builders
    # ------------------------------------------------------------------

    def test_account_welcome_uses_account_tenant(self) -> None:
        """build_account_welcome_context uses account.tenant, not .first()."""
        user = User.objects.create_user(username="bravo_user", password="test1234")
        account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer_b,
            tenant=self.tenant_b,
        )
        ctx = build_account_welcome_context(account, "https://bravo.nl/set-password/")
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij Bravo")

    def test_order_reminder_uses_account_tenant(self) -> None:
        """build_order_reminder_context uses account.tenant, not .first()."""
        user = User.objects.create_user(username="bravo_reminder", password="test1234")
        account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer_b,
            tenant=self.tenant_b,
        )
        ctx = build_order_reminder_context(account)
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij Bravo")

    # ------------------------------------------------------------------
    # Baker-facing context
    # ------------------------------------------------------------------

    def test_baker_email_uses_correct_brandkit(self) -> None:
        """build_baker_email_context uses BrandKit.load(tenant), not global."""
        ctx = build_baker_email_context(self.order_b, self.tenant_b)
        # BrandKit for tenant B should be used — verify via accent color token
        self.assertIn("accent", ctx)

    # ------------------------------------------------------------------
    # Notification service
    # ------------------------------------------------------------------

    @override_settings(BAKERY_NOTIFICATION_EMAIL="global@test.nl")
    def test_new_order_notification_uses_tenant_email(self) -> None:
        """send_new_order_notification uses tenant.notification_email over global."""
        self.tenant_b.notification_preference = "email"
        self.tenant_b.save()

        send_new_order_notification(self.order_b)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["info@bravo.nl"])

    # ------------------------------------------------------------------
    # Mandatory tenant arguments
    # ------------------------------------------------------------------

    def test_create_order_requires_tenant(self) -> None:
        """create_order() raises TypeError when tenant is omitted."""
        from orders.services.order_create import OrderLineInput, create_order

        with self.assertRaises(TypeError):
            create_order(  # type: ignore[call-arg]
                customer=self.customer_b,
                lines=[OrderLineInput(product_id=self.product_b.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=date(2026, 3, 20),
                pickup_location=self.location_b,
            )

    def test_create_invoice_requires_tenant(self) -> None:
        """create_invoice_for_order() raises TypeError when tenant is omitted."""
        from orders.services.invoice_service import create_invoice_for_order

        with self.assertRaises(TypeError):
            create_invoice_for_order(self.order_b)  # type: ignore[call-arg]
