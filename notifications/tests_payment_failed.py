"""Tests for payment failed email template."""

from __future__ import annotations

from decimal import Decimal

from django.core import mail
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_payment_failed_context
from notifications.services import send_payment_failed
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class PaymentFailedTestCase(TestCase):
    """Base test case with common setup."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.company_phone = "+31612345678"
        self.tenant.notification_email = "info@testbakkerij.nl"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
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
        self.retry_url = "https://checkout.mollie.com/retry/abc123"

    def _render(self, retry_url: str = "") -> str:
        """Render payment failed template."""
        context = build_payment_failed_context(self.order, retry_url=retry_url or self.retry_url)
        return render_to_string("emails/payment_failed.html", context)


class TemplateRenderingTests(PaymentFailedTestCase):
    """Tests for payment failed template rendering."""

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_status_banner_text(self) -> None:
        """Status banner shows 'Betaling niet gelukt'."""
        html = self._render()
        self.assertIn("De betaling is helaas niet gelukt!", html)

    def test_status_banner_uses_danger_color(self) -> None:
        """Status banner uses danger (red) color."""
        context = build_payment_failed_context(self.order, retry_url=self.retry_url)
        html = render_to_string("emails/payment_failed.html", context)
        self.assertIn(context["danger"], html)
        self.assertIn(context["danger_tint"], html)

    def test_cta_contains_retry_url(self) -> None:
        """CTA button contains the Mollie retry URL."""
        html = self._render()
        self.assertIn("Opnieuw betalen", html)
        self.assertIn(self.retry_url, html)

    def test_retry_url_is_clickable_link(self) -> None:
        """Retry URL appears as an href attribute."""
        html = self._render()
        self.assertIn(f'href="{self.retry_url}"', html)

    def test_preheader_under_90_chars(self) -> None:
        """Preheader text is under 90 characters."""
        context = build_payment_failed_context(self.order, retry_url=self.retry_url)
        preheader = context["preheader"]
        self.assertLess(
            len(preheader),
            90,
            f"Preheader is {len(preheader)} chars: {preheader!r}",
        )

    def test_contains_product_rows(self) -> None:
        """Template contains product rows."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("3&nbsp;x", html)

    def test_contains_total(self) -> None:
        """Template shows the order total."""
        html = self._render()
        self.assertIn("7,50", html)


class SendPaymentFailedTests(PaymentFailedTestCase):
    """Tests for send_payment_failed service function."""

    def test_sends_email_to_customer(self) -> None:
        """send_payment_failed sends email to customer."""
        result = send_payment_failed(self.order, retry_url=self.retry_url)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_email_contains_retry_url(self) -> None:
        """Sent email HTML body contains the retry URL."""
        from django.core.mail import EmailMultiAlternatives

        send_payment_failed(self.order, retry_url=self.retry_url)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html_content = str(msg.alternatives[0][0])
        self.assertIn(self.retry_url, html_content)
