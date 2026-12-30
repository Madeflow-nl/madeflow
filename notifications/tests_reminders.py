"""Tests for checkout reminder and payment reminder flow."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from notifications.context import (
    build_checkout_reminder_context,
    build_payment_reminder_context,
)
from notifications.management.commands.send_order_reminders import (
    Command as SendOrderRemindersCommand,
)
from notifications.services import send_checkout_reminder, send_payment_reminder
from orders.models import Order, OrderLine, PickupLocation
from payments.models import Payment
from products.models import Product


class ReminderTestCase(TestCase):
    """Base test case with common setup for reminder tests."""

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
        self.retry_url = "https://testbakkerij.nl/bestelling/abc123/betalen/"


# ---------------------------------------------------------------------------
# Command selection tests
# ---------------------------------------------------------------------------


class CheckoutReminderSelectionTests(ReminderTestCase):
    """Tests for 1h checkout reminder order selection."""

    def _create_pending_order(self, created_at: datetime | None = None, **kwargs: object) -> Order:
        """Create a pending order for testing."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            **kwargs,
        )
        if created_at:
            Order.objects.filter(pk=order.pk).update(created_at=created_at)
            order.refresh_from_db()
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        return order

    def test_selects_pending_order_older_than_1h_without_payments(self) -> None:
        """1h check: selects order pending > 1h without payments."""
        order = self._create_pending_order(
            created_at=self.now - timedelta(hours=2),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])
        order.refresh_from_db()
        self.assertIsNotNone(order.checkout_reminder_sent_at)

    def test_skips_order_of_customer_without_email(self) -> None:
        """Klant zonder e-mail: geen kandidaat, geen 'Failed' elk kwartier."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self._create_pending_order(created_at=self.now - timedelta(hours=2))
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(mail.outbox, [])
        self.assertNotIn("Failed", out.getvalue())

    def test_skips_order_pending_less_than_1h(self) -> None:
        """1h check: skips order pending < 1h."""
        self._create_pending_order(
            created_at=self.now - timedelta(minutes=30),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_order_with_payment(self) -> None:
        """1h check: skips order with a payment (even if failed)."""
        order = self._create_pending_order(
            created_at=self.now - timedelta(hours=2),
        )
        Payment.objects.create(
            order=order,
            status="failed",
            amount=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_order_with_checkout_reminder_already_sent(self) -> None:
        """1h check: skips order with checkout_reminder_sent_at filled."""
        self._create_pending_order(
            created_at=self.now - timedelta(hours=2),
            checkout_reminder_sent_at=self.now - timedelta(hours=1),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)


class PaymentReminderSelectionTests(ReminderTestCase):
    """Tests for 24h payment reminder order selection."""

    def _create_failed_order(self, **kwargs: object) -> Order:
        """Create a failed order for testing."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="failed",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            payment_failed_at=self.now - timedelta(hours=48),
            **kwargs,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        return order

    def test_selects_failed_order_older_than_24h(self) -> None:
        """24h check: selects order failed > 24h."""
        order = self._create_failed_order()
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])
        order.refresh_from_db()
        self.assertIsNotNone(order.payment_reminder_sent_at)

    def test_skips_failed_order_of_customer_without_email(self) -> None:
        """Klant zonder e-mail: geen kandidaat, geen 'Failed' elk kwartier."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self._create_failed_order()
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(mail.outbox, [])
        self.assertNotIn("Failed", out.getvalue())

    def test_skips_failed_order_less_than_24h(self) -> None:
        """24h check: skips order failed < 24h."""
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="failed",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
            payment_failed_at=self.now - timedelta(hours=12),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_order_with_payment_reminder_already_sent(self) -> None:
        """24h check: skips order with payment_reminder_sent_at filled."""
        self._create_failed_order(
            payment_reminder_sent_at=self.now - timedelta(hours=12),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)

    def test_skips_webshoporder_na_de_dag(self) -> None:
        """Afhaaldag voorbij: geen herinnering, betalen kan niet meer (checkout-post punt 5)."""
        order = self._create_failed_order(created_via="webshop", payment_method="mollie")
        Order.objects.filter(pk=order.pk).update(
            pickup_date=timezone.localdate() - timedelta(days=1)
        )
        call_command("send_order_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.payment_reminder_sent_at)

    def test_webshoporder_voor_de_dag_krijgt_herinnering(self) -> None:
        order = self._create_failed_order(created_via="webshop", payment_method="mollie")
        Order.objects.filter(pk=order.pk).update(
            pickup_date=timezone.localdate() + timedelta(days=2)
        )
        call_command("send_order_reminders", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_race_condition_skips_processing_order(self) -> None:
        """Race condition: skips order that became processing."""
        order = self._create_failed_order()
        # Simulate race condition: order status changes after query
        out = StringIO()
        # Change status after order was created (simulates payment arriving)
        Order.objects.filter(pk=order.pk).update(status="processing")
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 0)


# ---------------------------------------------------------------------------
# Template rendering tests
# ---------------------------------------------------------------------------


class CheckoutReminderTemplateTests(ReminderTestCase):
    """Tests for checkout reminder template rendering."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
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

    def _render(self, retry_url: str = "") -> str:
        context = build_checkout_reminder_context(self.order, retry_url=retry_url or self.retry_url)
        return render_to_string("emails/checkout_reminder.html", context)

    def test_renders_without_errors(self) -> None:
        """Checkout reminder template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_soft_tone_no_status_banner(self) -> None:
        """Checkout reminder has soft tone, no status banner."""
        html = self._render()
        self.assertNotIn("De betaling niet gelukt!", html)
        self.assertNotIn("Rond je bestelling af!", html)
        self.assertIn("staat nog open", html)

    def test_single_product_subject(self) -> None:
        """Checkout reminder 1 product: generic subject (no product name)."""
        context = build_checkout_reminder_context(self.order, retry_url=self.retry_url)
        self.assertIn("Je bestelling staat nog open!", context["subject"])

    def test_multiple_products_generic_subject(self) -> None:
        """Checkout reminder multiple products: generic subject."""
        product2 = Product.objects.create(
            tenant=self.tenant,
            name="Broodje",
            sku="BRO-001",
            is_active=True,
        )
        OrderLine.objects.create(
            order=self.order,
            product=product2,
            quantity=2,
            unit_price=Decimal("3.00"),
            total_price=Decimal("6.00"),
        )
        context = build_checkout_reminder_context(self.order, retry_url=self.retry_url)
        self.assertNotIn("Croissant", context["subject"])
        self.assertEqual(context["subject"], "Je bestelling staat nog open!")

    def test_cta_contains_retry_url(self) -> None:
        """CTA button contains the retry URL."""
        html = self._render()
        self.assertIn("Bestelling afronden", html)
        self.assertIn(self.retry_url, html)

    def test_contains_product_rows(self) -> None:
        """Template shows product rows."""
        html = self._render()
        self.assertIn("Croissant", html)
        self.assertIn("3&nbsp;x", html)


class PaymentReminderTemplateTests(ReminderTestCase):
    """Tests for payment reminder template rendering."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="failed",
            order_date=self.now,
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

    def _render(self, retry_url: str = "") -> str:
        context = build_payment_reminder_context(self.order, retry_url=retry_url or self.retry_url)
        return render_to_string("emails/payment_reminder.html", context)

    def test_renders_without_errors(self) -> None:
        """Payment reminder template renders without errors."""
        html = self._render()
        self.assertIsInstance(html, str)
        self.assertGreater(len(html), 0)

    def test_warning_banner(self) -> None:
        """Payment reminder has orange warning banner."""
        html = self._render()
        self.assertIn("Rond je bestelling af!", html)

    def test_urgency_text(self) -> None:
        """Payment reminder shows urgency/deadline text."""
        html = self._render()
        self.assertIn("automatisch geannuleerd", html)
        self.assertIn("automatisch geannuleerd", html)

    def test_cta_contains_retry_url(self) -> None:
        """CTA button contains the retry URL."""
        html = self._render()
        self.assertIn("Bestelling afronden", html)
        self.assertIn(self.retry_url, html)

    def test_contains_product_rows(self) -> None:
        """Template shows product rows."""
        html = self._render()
        self.assertIn("Croissant", html)


# ---------------------------------------------------------------------------
# Dry run tests
# ---------------------------------------------------------------------------


class DryRunTests(ReminderTestCase):
    """Tests for --dry-run flag."""

    def test_dry_run_does_not_send_emails(self) -> None:
        """--dry-run does not send any emails."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        Order.objects.filter(pk=order.pk).update(
            created_at=self.now - timedelta(hours=2),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_order_reminders", "--dry-run", stdout=out)
        self.assertEqual(len(mail.outbox), 0)
        order.refresh_from_db()
        self.assertIsNone(order.checkout_reminder_sent_at)

    def test_dry_run_shows_output(self) -> None:
        """--dry-run shows correct output."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        Order.objects.filter(pk=order.pk).update(
            created_at=self.now - timedelta(hours=2),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_order_reminders", "--dry-run", stdout=out)
        output = out.getvalue()
        self.assertIn("[DRY RUN]", output)
        self.assertIn("checkout_reminder", output)

    def test_without_dry_run_sends_and_sets_timestamps(self) -> None:
        """Without --dry-run, sends emails and sets timestamps."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        Order.objects.filter(pk=order.pk).update(
            created_at=self.now - timedelta(hours=2),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )
        out = StringIO()
        call_command("send_order_reminders", stdout=out)
        self.assertEqual(len(mail.outbox), 1)
        order.refresh_from_db()
        self.assertIsNotNone(order.checkout_reminder_sent_at)


# ---------------------------------------------------------------------------
# Send function tests
# ---------------------------------------------------------------------------


class SendCheckoutReminderTests(ReminderTestCase):
    """Tests for send_checkout_reminder service function."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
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
        """send_checkout_reminder sends email to customer."""
        result = send_checkout_reminder(self.order, retry_url=self.retry_url)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_email_contains_retry_url(self) -> None:
        """Sent email HTML body contains the retry URL."""
        send_checkout_reminder(self.order, retry_url=self.retry_url)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html_content = str(msg.alternatives[0][0])
        self.assertIn(self.retry_url, html_content)


class SendPaymentReminderTests(ReminderTestCase):
    """Tests for send_payment_reminder service function."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="failed",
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
        """send_payment_reminder sends email to customer."""
        result = send_payment_reminder(self.order, retry_url=self.retry_url)
        self.assertTrue(result)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    def test_email_contains_retry_url(self) -> None:
        """Sent email HTML body contains the retry URL."""
        send_payment_reminder(self.order, retry_url=self.retry_url)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        html_content = str(msg.alternatives[0][0])
        self.assertIn(self.retry_url, html_content)


class RetryLinkInReminderMailTests(ReminderTestCase):
    """De knop in de herinneringsmail moet ergens op uitkomen.

    Regressie: de cron linkte naar ``/betaling/opnieuw/<token>/``, en dat
    endpoint is POST-only. Een klik in een mail is een GET, dus de klant die na
    de herinnering alsnog wilde betalen kreeg een kale 405. Nu wijst de link
    naar de pagina waar de knop staat; die knop doet de POST.
    """

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
            order_date=self.now,
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )

    def test_link_wijst_naar_de_pagina_met_de_knop(self) -> None:
        order = self._order()

        url = SendOrderRemindersCommand()._get_retry_url(order)

        # Niet hard op "testbakkerij.nl": het domein is hier niet geverifieerd,
        # dus get_shop_domain() geeft terecht het staging-subdomein.
        self.assertEqual(
            url,
            f"https://{self.tenant.get_shop_domain()}/betaling/mislukt/{order.tracking_token}/",
        )

    def test_link_wijst_niet_naar_het_post_only_endpoint(self) -> None:
        order = self._order()

        self.assertNotIn("/betaling/opnieuw/", SendOrderRemindersCommand()._get_retry_url(order))

    def test_link_werkt_ook_zonder_eigen_domein(self) -> None:
        """Zonder eigen domein viel de knop eerder helemaal weg uit de mail."""
        self.tenant.domain = ""
        self.tenant.save(update_fields=["domain"])
        order = self._order()

        url = SendOrderRemindersCommand()._get_retry_url(order)

        self.assertTrue(url.startswith("https://"), f"Geen absolute URL: {url!r}")
        self.assertIn(self.tenant.get_shop_domain(), url)


class ResendKrijgtOokEenBetaalknopTests(ReminderTestCase):
    """De bakker die vanuit de backoffice opnieuw verstuurt, stuurt geen kale mail.

    `payment_reminder` staat wel in de resend-lijst maar niet in
    MAIL_TYPE_REGISTRY, dus die valt terug op de directe send-functie. Die werd
    aangeroepen met alleen een order, en de templates tonen de knop alleen
    `{% if retry_url %}`: de klant kreeg een betalingsherinnering zonder enige
    manier om te betalen.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="pending",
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

    def _html_van_laatste_mail(self) -> str:
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        assert isinstance(msg, EmailMultiAlternatives)
        return str(msg.alternatives[0][0])

    def test_zonder_meegegeven_url_toch_een_knop(self) -> None:
        send_payment_reminder(self.order)

        self.assertIn(
            f"/betaling/mislukt/{self.order.tracking_token}/", self._html_van_laatste_mail()
        )

    def test_meegegeven_url_wint(self) -> None:
        """Het vangnet mag een caller die de URL wel kent niet overrulen."""
        send_payment_reminder(self.order, retry_url="https://elders.nl/betaal/")

        self.assertIn("https://elders.nl/betaal/", self._html_van_laatste_mail())

    def test_checkout_reminder_krijgt_dezelfde_terugval(self) -> None:
        send_checkout_reminder(self.order)

        self.assertIn(
            f"/betaling/mislukt/{self.order.tracking_token}/", self._html_van_laatste_mail()
        )
