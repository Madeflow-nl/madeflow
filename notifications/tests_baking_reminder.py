"""Tests for baking day reminder email template and management command."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_baking_reminder_context
from notifications.services.preferences import send_baking_reminder
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class BakingReminderTestCase(TestCase):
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
        self.now = timezone.now()
        self.tomorrow = (self.now + timedelta(days=1)).date()


# ---------------------------------------------------------------------------
# Template rendering tests
# ---------------------------------------------------------------------------


class TemplateRenderingTests(BakingReminderTestCase):
    """Tests for baking reminder template rendering."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=self.tomorrow,
            status="processing",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def _render(self) -> str:
        context = build_baking_reminder_context(self.order)
        return render_to_string("emails/baking_reminder.html", context)

    def test_renders_without_errors(self) -> None:
        """Template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_no_status_banner(self) -> None:
        """Baking reminder has no status banner."""
        html = self._render()
        self.assertNotIn("Je bestelling is gelukt!", html)
        self.assertNotIn("De betaling niet gelukt!", html)
        self.assertNotIn("Rond je bestelling af!", html)
        self.assertNotIn("Bestelling geannuleerd", html)

    def test_product_names_visible(self) -> None:
        """Product names are shown in the email."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("3x", html)

    def test_no_prices_in_email(self) -> None:
        """Baking reminder does not contain prices."""
        html = self._render()
        self.assertNotIn("7.50", html)
        self.assertNotIn("2.50", html)
        self.assertNotIn("&euro;", html)

    def test_pickup_block_present(self) -> None:
        """Pickup block is included with location info."""
        html = self._render()
        self.assertIn("Winkel", html)
        self.assertIn("Ophalen op", html)

    def test_warm_tone(self) -> None:
        """Email uses warm, personal tone."""
        html = self._render()
        self.assertIn("speciaal voor jou", html)
        self.assertIn("bakken we speciaal voor jou", html)

    def test_cta_links_to_status_url(self) -> None:
        """CTA links to order status page when tracking token exists."""
        import uuid

        token = uuid.uuid4()
        self.order.tracking_token = token
        self.order.save(update_fields=["tracking_token"])
        html = self._render()
        self.assertIn("Bekijk je bestelling", html)
        self.assertIn(str(token), html)


# ---------------------------------------------------------------------------
# Command selection tests
# ---------------------------------------------------------------------------


class CommandSelectionTests(BakingReminderTestCase):
    """Tests for send_baking_reminders command order selection."""

    def _create_order(self, pickup_date: object = None, **kwargs: object) -> Order:
        """Create an order for testing."""
        defaults: dict[str, object] = {
            "customer": self.customer,
            "pickup_location": self.location,
            "pickup_date": pickup_date or self.tomorrow,
            "status": "processing",
            "order_date": self.now,
            "total": Decimal("7.50"),
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        defaults["tenant"] = self.tenant
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        return order

    def test_selects_orders_with_pickup_tomorrow(self) -> None:
        """Command selects orders with pickup_date = tomorrow."""
        order = self._create_order()
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])
        order.refresh_from_db()
        self.assertIsNotNone(order.baking_reminder_sent_at)

    def test_skips_orders_with_pickup_today(self) -> None:
        """Command skips orders with pickup_date = today."""
        today = self.now.date()
        self._create_order(pickup_date=today)
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_orders_with_pickup_day_after_tomorrow(self) -> None:
        """Command skips orders with pickup_date = day after tomorrow."""
        day_after = (self.now + timedelta(days=2)).date()
        self._create_order(pickup_date=day_after)
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_non_processing_orders(self) -> None:
        """Command skips orders with status != processing."""
        self._create_order(status="pending")
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_orders_with_reminder_already_sent(self) -> None:
        """Command skips orders with baking_reminder_sent_at filled."""
        self._create_order(baking_reminder_sent_at=self.now)
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)


# ---------------------------------------------------------------------------
# Dry run tests
# ---------------------------------------------------------------------------


class DryRunTests(BakingReminderTestCase):
    """Tests for --dry-run flag."""

    def test_dry_run_does_not_send_emails(self) -> None:
        """--dry-run does not send any emails."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=self.tomorrow,
            status="processing",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_baking_reminders", "--dry-run", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        output = out.getvalue()
        self.assertIn("[DRY RUN]", output)
        self.assertIn("baking_reminder", output)
        order.refresh_from_db()
        self.assertIsNone(order.baking_reminder_sent_at)

    def test_sends_and_sets_timestamp(self) -> None:
        """Without --dry-run, sends email and sets baking_reminder_sent_at."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=self.tomorrow,
            status="processing",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_baking_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.baking_reminder_sent_at)


# ---------------------------------------------------------------------------
# Send function tests
# ---------------------------------------------------------------------------


class SendBakingReminderTests(BakingReminderTestCase):
    """Tests for send_baking_reminder service function."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=self.tomorrow,
            status="processing",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def test_sends_email_to_customer(self) -> None:
        """send_baking_reminder sends email to customer."""
        result = send_baking_reminder(self.order)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_no_email_without_customer(self) -> None:
        """send_baking_reminder returns False without customer email."""
        self.customer.email = ""
        self.customer.save()
        result = send_baking_reminder(self.order)
        self.assertFalse(result)
        self.assertEqual(len(mail.outbox), 0)
