"""Tests for baker new order notification email template."""

from __future__ import annotations

from decimal import Decimal

from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import MADEFLOW_TOKENS, build_new_order_bakery_context
from notifications.services import send_new_order_notification
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class BakerNotificationTestCase(TestCase):
    """Base test case with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
            phone="+31612345678",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            type="shop",
            is_active=True,
            opening_hours="Ma-Vr 8:00-17:00",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CROI-001",
            is_active=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        self.order_line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def _render(self) -> str:
        """Render the baker notification template with full context."""
        context = build_new_order_bakery_context(self.order)
        return render_to_string("emails/baker_new_order.html", context)


class TemplateRenderingTests(BakerNotificationTestCase):
    """Tests for baker notification template rendering."""

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_transaction_fee_visible_when_set(self) -> None:
        """Transaction fee is visible in price breakdown when provided."""
        context = build_new_order_bakery_context(self.order)
        context["transaction_fee"] = "0.29"
        context["net_amount"] = "7.21"
        html = render_to_string("emails/baker_new_order.html", context)
        self.assertIn("Transactiekosten", html)
        self.assertIn("0.29", html)

    def test_net_amount_visible_when_set(self) -> None:
        """Net amount is visible when transaction_fee is provided."""
        context = build_new_order_bakery_context(self.order)
        context["transaction_fee"] = "0.29"
        context["net_amount"] = "7.21"
        html = render_to_string("emails/baker_new_order.html", context)
        self.assertIn("Netto uitbetaling", html)
        self.assertIn("7.21", html)

    def test_uses_madeflow_branding(self) -> None:
        """Template uses MadeFlow branding, not BrandKit colors."""
        html = self._render()
        # MadeFlow sage-green accent (#5A8A4A) should be in rendered output
        self.assertIn(MADEFLOW_TOKENS["accent"], html)
        # BrandKit accent (#c9a961) should NOT be in rendered output
        self.assertNotIn("#c9a961", html)

    def test_madeflow_huisstijl_logo_and_footer(self) -> None:
        """MadeFlow logo, footer-flourish and baker-specific footer copy are present."""
        html = self._render()
        # Logo en flourish worden via absolute madeflow.nl-URLs geladen
        self.assertIn("madeflow-logo-horizontal.png", html)
        self.assertIn("madeflow-footer-flourish.png", html)
        # Bakker-zin, niet de klant-zin ("je hebt een bestelling geplaatst")
        self.assertIn("jouw MadeFlow-webshop", html)
        self.assertNotIn("omdat je een bestelling hebt geplaatst", html)

    def test_contains_payment_method(self) -> None:
        """Betaalwijze row shows the human-readable payment method."""
        self.order.payment_method = "mollie"
        self.order.save()
        html = self._render()
        self.assertIn("Betaalwijze", html)
        self.assertIn("Online betaling", html)

    def test_contains_customer_details(self) -> None:
        """Template shows customer name, email, and phone."""
        html = self._render()
        self.assertIn("Jan Jansen", html)
        self.assertIn("jan@example.com", html)
        self.assertIn("+31612345678", html)

    def test_contains_product_rows(self) -> None:
        """Template shows product rows."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("3&nbsp;x", html)

    def test_contains_pickup_info(self) -> None:
        """Template shows pickup info for pickup orders."""
        html = self._render()
        self.assertIn("Winkel Centrum", html)
        self.assertIn("Afhaalinfo", html)

    def test_cta_links_to_backoffice(self) -> None:
        """CTA button links to backoffice when URL is provided."""
        context = build_new_order_bakery_context(self.order)
        context["backoffice_url"] = "https://app.testbakkerij.nl/orders/1/"
        html = render_to_string("emails/baker_new_order.html", context)
        self.assertIn("Bekijk in backoffice", html)
        self.assertIn("https://app.testbakkerij.nl/orders/1/", html)


class NotificationPreferenceTests(BakerNotificationTestCase):
    """Tests for notification_preference behavior."""

    @override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
    def test_inbox_preference_does_not_send_email(self) -> None:
        """notification_preference='inbox' means email is NOT sent."""
        self.tenant.notification_preference = "inbox"
        self.tenant.save()
        result = send_new_order_notification(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
    def test_email_preference_sends_email(self) -> None:
        """notification_preference='email' means email IS sent."""
        self.tenant.notification_preference = "email"
        self.tenant.save()
        result = send_new_order_notification(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
    def test_both_preference_sends_email(self) -> None:
        """notification_preference='both' means email IS sent."""
        self.tenant.notification_preference = "both"
        self.tenant.save()
        result = send_new_order_notification(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
