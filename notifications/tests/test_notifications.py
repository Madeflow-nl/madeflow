"""Tests for notifications app."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import (
    build_new_order_bakery_context,
    build_order_confirmation_context,
    build_payment_failed_context,
)
from notifications.services import render_email
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class EmailTemplateTestCase(TestCase):
    """Base test case with common test data setup."""

    def setUp(self) -> None:
        """Set up test data."""
        # Load default tenant (pk=1, created by migration)
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.slug = "test-bakkerij"
        self.tenant.save()

        # Get or create brandkit (singleton)
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.app_title = "Test Bakkerij"
        self.brandkit.color_accent = "#c9a961"
        self.brandkit.font_family = "Arial, sans-serif"
        self.brandkit.save()

        # Create customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )

        # Create pickup location
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            type="shop",
            is_active=True,
        )

        # Create product
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CROI-001",
            is_active=True,
        )

        # Create order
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

        # Create order line
        self.order_line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )


class TemplateRenderingTest(EmailTemplateTestCase):
    """Tests for email template rendering."""

    def test_order_confirmation_renders_without_errors(self) -> None:
        """order_confirmed_pickup.html (de echte afhaalbevestiging) rendert zonder fouten."""
        context = build_order_confirmation_context(self.order)
        subject, html_body = render_email(
            "emails/order_confirmed_pickup.html",
            context,
        )
        self.assertIsInstance(html_body, str)
        self.assertGreater(len(html_body), 0)

    def test_new_order_bakery_renders_without_errors(self) -> None:
        """new_order_bakery.html renders without errors."""
        context = build_new_order_bakery_context(self.order)
        subject, html_body = render_email(
            "emails/baker_new_order.html",
            context,
        )
        self.assertIsInstance(html_body, str)
        self.assertGreater(len(html_body), 0)

    def test_payment_failed_renders_without_errors(self) -> None:
        """payment_failed.html renders without errors."""
        context = build_payment_failed_context(self.order, retry_url="https://example.com/retry")
        subject, html_body = render_email(
            "emails/payment_failed.html",
            context,
        )
        self.assertIsInstance(html_body, str)
        self.assertGreater(len(html_body), 0)

    def test_order_confirmation_contains_order_number(self) -> None:
        """order_confirmation contains order number."""
        context = build_order_confirmation_context(self.order)
        subject, html_body = render_email(
            "emails/order_confirmed_pickup.html",
            context,
        )
        self.assertIn(self.order.order_number, html_body)

    def test_order_confirmation_contains_product_names(self) -> None:
        """order_confirmation contains product names."""
        context = build_order_confirmation_context(self.order)
        subject, html_body = render_email(
            "emails/order_confirmed_pickup.html",
            context,
        )
        self.assertIn("Croissant", html_body)

    def test_order_confirmation_contains_total(self) -> None:
        """order_confirmation contains total amount."""
        context = build_order_confirmation_context(self.order)
        subject, html_body = render_email(
            "emails/order_confirmed_pickup.html",
            context,
        )
        self.assertIn("7,50", html_body)

    def test_new_order_bakery_contains_order_number(self) -> None:
        """new_order_bakery contains order number."""
        context = build_new_order_bakery_context(self.order)
        subject, html_body = render_email(
            "emails/baker_new_order.html",
            context,
        )
        self.assertIn(self.order.order_number, html_body)

    def test_new_order_bakery_contains_customer_name(self) -> None:
        """new_order_bakery contains customer name."""
        context = build_new_order_bakery_context(self.order)
        subject, html_body = render_email(
            "emails/baker_new_order.html",
            context,
        )
        self.assertIn("Jan Jansen", html_body)

    def test_payment_failed_contains_order_number(self) -> None:
        """payment_failed contains order number."""
        context = build_payment_failed_context(self.order)
        subject, html_body = render_email(
            "emails/payment_failed.html",
            context,
        )
        self.assertIn(self.order.order_number, html_body)

    def test_payment_failed_contains_retry_link(self) -> None:
        """payment_failed contains retry link when provided."""
        retry_url = "https://example.com/retry/abc123"
        context = build_payment_failed_context(self.order, retry_url=retry_url)
        subject, html_body = render_email(
            "emails/payment_failed.html",
            context,
        )
        self.assertIn(retry_url, html_body)


class ContextBuilderTest(EmailTemplateTestCase):
    """Tests for context builder functions."""

    def test_order_confirmation_context_returns_dict(self) -> None:
        """build_order_confirmation_context returns a dict."""
        context = build_order_confirmation_context(self.order)
        self.assertIsInstance(context, dict)

    def test_order_confirmation_context_has_expected_keys(self) -> None:
        """build_order_confirmation_context contains expected keys."""
        context = build_order_confirmation_context(self.order)
        expected_keys = [
            "subject",
            "order_number",
            "order_date",
            "customer_name",
            "order_lines",
            "total_incl_vat",
            "fulfilment_type",
            "pickup_date",
            "pickup_location",
            "tracking_url",
            "logo_url",
            "primary_color",
            "font_family",
            "tenant_name",
        ]
        for key in expected_keys:
            self.assertIn(key, context, f"Missing key: {key}")

    def test_order_confirmation_context_has_brandkit_data(self) -> None:
        """build_order_confirmation_context includes BrandKit data."""
        context = build_order_confirmation_context(self.order)
        self.assertEqual(context["primary_color"], "#c9a961")
        self.assertEqual(context["font_family"], "Arial, Helvetica, sans-serif")

    def test_order_confirmation_context_has_tenant_name(self) -> None:
        """build_order_confirmation_context includes tenant name."""
        context = build_order_confirmation_context(self.order)
        self.assertEqual(context["tenant_name"], "Test Bakkerij")

    def test_new_order_bakery_context_returns_dict(self) -> None:
        """build_new_order_bakery_context returns a dict."""
        context = build_new_order_bakery_context(self.order)
        self.assertIsInstance(context, dict)

    def test_new_order_bakery_context_has_expected_keys(self) -> None:
        """build_new_order_bakery_context contains expected keys."""
        context = build_new_order_bakery_context(self.order)
        expected_keys = [
            "subject",
            "order_number",
            "customer_name",
            "item_count",
            "total_incl_vat",
            "fulfilment_type",
            "pickup_date",
            "pickup_location",
            "backoffice_url",
            "logo_url",
            "accent",
            "font_body",
        ]
        for key in expected_keys:
            self.assertIn(key, context, f"Missing key: {key}")

    def test_new_order_bakery_context_uses_madeflow_branding(self) -> None:
        """build_new_order_bakery_context uses MadeFlow branding, not BrandKit."""
        from notifications.context import MADEFLOW_TOKENS

        context = build_new_order_bakery_context(self.order)
        self.assertEqual(context["accent"], MADEFLOW_TOKENS["accent"])

    def test_payment_failed_context_returns_dict(self) -> None:
        """build_payment_failed_context returns a dict."""
        context = build_payment_failed_context(self.order)
        self.assertIsInstance(context, dict)

    def test_payment_failed_context_has_expected_keys(self) -> None:
        """build_payment_failed_context contains expected keys."""
        context = build_payment_failed_context(self.order)
        expected_keys = [
            "subject",
            "order_number",
            "customer_name",
            "total_incl_vat",
            "retry_url",
            "logo_url",
            "primary_color",
            "font_family",
            "tenant_name",
        ]
        for key in expected_keys:
            self.assertIn(key, context, f"Missing key: {key}")

    def test_payment_failed_context_has_brandkit_data(self) -> None:
        """build_payment_failed_context includes BrandKit data."""
        context = build_payment_failed_context(self.order)
        self.assertEqual(context["primary_color"], "#c9a961")

    def test_payment_failed_context_includes_retry_url(self) -> None:
        """build_payment_failed_context includes provided retry_url."""
        retry_url = "https://example.com/retry/test"
        context = build_payment_failed_context(self.order, retry_url=retry_url)
        self.assertEqual(context["retry_url"], retry_url)

    def test_context_uses_tenant_name(self) -> None:
        """Context uses tenant name from order's tenant."""
        context = build_order_confirmation_context(self.order)
        self.assertEqual(context["tenant_name"], self.tenant.name)


class SendEmailTest(EmailTemplateTestCase):
    """Tests for send_email service function."""

    def test_send_email_success(self) -> None:
        """send_email returns True and sends email."""
        from notifications.services import send_email

        result = send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
        )
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["test@example.com"])

    def test_send_email_has_html_content(self) -> None:
        """Sent email has HTML alternative."""
        from notifications.services import send_email

        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
        )
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        # Multipart: plain text body + HTML alternative
        self.assertEqual(msg.content_subtype, "plain")
        assert isinstance(msg, EmailMultiAlternatives)
        self.assertEqual(len(msg.alternatives), 1)
        self.assertEqual(msg.alternatives[0][1], "text/html")

    def test_send_email_uses_subject_from_context(self) -> None:
        """Sent email uses subject from rendered context."""
        from notifications.services import send_email

        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Je bestelling is gelukt", mail.outbox[0].subject)

    def test_send_email_without_recipient_returns_false(self) -> None:
        """send_email returns False when recipient is empty."""
        from notifications.services import send_email

        result = send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="",
        )
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    def test_send_email_with_custom_from(self) -> None:
        """send_email uses custom from_email when provided."""
        from notifications.services import send_email

        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
            from_email="custom@bakkerij.nl",
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].from_email, "custom@bakkerij.nl")

    def test_send_email_with_empty_subject_returns_false(self) -> None:
        """send_email returns False when subject is empty."""
        from notifications.services import send_email

        result = send_email(
            template_name="emails/order_confirmed_pickup.html",
            context={"subject": ""},
            recipient_email="test@example.com",
        )
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    @patch(
        "notifications.services.EmailMultiAlternatives.send", side_effect=Exception("SMTP error")
    )
    def test_send_email_handles_send_failure(self, mock_send: MagicMock) -> None:
        """send_email returns False on send failure without crashing."""
        from notifications.services import send_email

        result = send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
        )
        self.assertFalse(result)


class ConvenienceSendTest(EmailTemplateTestCase):
    """Tests for convenience send functions."""

    def test_send_order_confirmation_success(self) -> None:
        """send_order_confirmation sends to customer email."""
        from notifications.services import send_order_confirmation

        result = send_order_confirmation(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])
        self.assertIn("Je bestelling is gelukt", mail.outbox[0].subject)

    def test_send_order_confirmation_no_email(self) -> None:
        """send_order_confirmation returns False when customer has no email."""
        from notifications.services import send_order_confirmation

        self.customer.email = ""
        self.customer.save()
        result = send_order_confirmation(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    def test_send_order_confirmation_no_customer(self) -> None:
        """send_order_confirmation returns False when order has no customer."""
        from notifications.services import send_order_confirmation

        self.order.customer = None  # type: ignore[assignment]
        result = send_order_confirmation(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="bakker@test.nl")
    def test_send_new_order_notification_success(self) -> None:
        """send_new_order_notification sends to bakery email."""
        from notifications.services import send_new_order_notification

        result = send_new_order_notification(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["bakker@test.nl"])

    @override_settings(BAKERY_NOTIFICATION_EMAIL="")
    def test_send_new_order_notification_no_email_configured(self) -> None:
        """send_new_order_notification returns False when not configured."""
        from notifications.services import send_new_order_notification

        result = send_new_order_notification(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)

    def test_send_payment_failed_success(self) -> None:
        """send_payment_failed sends to customer email."""
        from notifications.services import send_payment_failed

        result = send_payment_failed(self.order, retry_url="https://example.com/retry")
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_send_payment_failed_no_email(self) -> None:
        """send_payment_failed returns False when customer has no email."""
        from notifications.services import send_payment_failed

        self.customer.email = ""
        self.customer.save()
        result = send_payment_failed(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)
