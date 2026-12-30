"""Tests for the generate_invoices management command."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine
from products.models import PriceCategory, Product, VatCategory


@override_settings(SITE_URL="https://test.madeflow.nl")
class GenerateInvoicesTestBase(TestCase):
    """Shared setup: tenant, customer, account, product, orderlines."""

    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.auto_send_invoices = False
        self.tenant.invoice_day_of_week = 0  # maandag
        self.tenant.notification_email = "bakker@test.nl"
        self.tenant.save()

        BrandKit.objects.all().delete()
        self.brandkit = BrandKit.objects.create(tenant=self.tenant, invoice_payment_terms_days=14)

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Hotel de Zon",
            email="hotel@example.com",
        )

        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)

        PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-GEN-001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        self.user = self._create_user("hoteluser")
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            invoice_frequency="weekly",
            next_invoice_date=date.today(),
        )

    def tearDown(self) -> None:
        cache.clear()

    def _create_user(self, username: str) -> Any:
        from django.contrib.auth.models import User

        return User.objects.create_user(username=username, password="test")

    def _create_completed_order(
        self,
        customer: Customer | None = None,
        pickup_date: date | None = None,
        total: Decimal = Decimal("25.00"),
        billing_email: str | None = None,
    ) -> Order:
        cust = customer or self.customer
        pd = pickup_date or date.today() - timedelta(days=1)
        email = billing_email if billing_email is not None else (cust.email or "test@example.com")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=cust,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=pd,
            total=total,
            billing_name=cust.name,
            billing_email=email,
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("5.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("2.25"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _run_command(self, *args: str) -> str:
        from django.core.management import call_command

        out = StringIO()
        call_command("generate_invoices", *args, stdout=out, stderr=StringIO())
        return out.getvalue()


class HappyPathAutoSendTest(GenerateInvoicesTestBase):
    """Auto-send: facturen worden direct verstuurd."""

    def test_auto_send_creates_and_sends(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.save()
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])
        self._create_completed_order()

        with patch("orders.services.invoice_email.enqueue_invoice_email") as mock_send:
            mock_send.return_value = True
            output = self._run_command()

        self.assertIn("sent=1", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)
        mock_send.assert_called_once()

        # next_invoice_date verschoven
        self.account.refresh_from_db()
        assert self.account.next_invoice_date is not None
        self.assertGreater(self.account.next_invoice_date, date.today())


class HappyPathDraftTest(GenerateInvoicesTestBase):
    """Niet auto-send: facturen als concept."""

    def test_draft_creates_invoice(self) -> None:
        self._create_completed_order()
        output = self._run_command()

        self.assertIn("created=1", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)

    def test_next_invoice_date_updated(self) -> None:
        self._create_completed_order()
        self._run_command()
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.next_invoice_date)
        assert self.account.next_invoice_date is not None
        self.assertGreater(self.account.next_invoice_date, date.today())

    def test_last_invoiced_at_set(self) -> None:
        self._create_completed_order()
        self._run_command()
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.last_invoiced_at)


class DryRunTest(GenerateInvoicesTestBase):
    """--dry-run logt maar wijzigt niets."""

    def test_dry_run_no_changes(self) -> None:
        self._create_completed_order()
        output = self._run_command("--dry-run")

        self.assertIn("DRY RUN", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 0)
        self.account.refresh_from_db()
        self.assertEqual(self.account.next_invoice_date, date.today())


class CreditRefundReverifyRoundTest(GenerateInvoicesTestBase):
    """De dagelijkse ronde vraagt open terugstortingen van creditfacturen na."""

    def test_vangnet_draait_per_tenant(self) -> None:
        with patch("orders.services.credit_refund_sync.reverify_open_credit_refunds") as reverify:
            self._run_command()
        reverify.assert_any_call(self.tenant)

    def test_vangnet_niet_bij_dry_run(self) -> None:
        with patch("orders.services.credit_refund_sync.reverify_open_credit_refunds") as reverify:
            self._run_command("--dry-run")
        reverify.assert_not_called()

    def test_samenvatting_ook_bij_alleen_mislukte_terugstorting(self) -> None:
        failures = [
            {"invoice_number": "CN-2026-0001", "customer_name": "", "amount": "4,50", "reason": ""}
        ]
        with (
            patch(
                "orders.services.credit_refund_sync.failed_credit_refunds", return_value=failures
            ),
            patch("orders.services.invoice_email.send_invoice_generation_summary") as summary,
        ):
            self._run_command()
        self.assertEqual(summary.call_args.kwargs["credit_refund_failures"], failures)

    def test_fout_in_vangnet_stopt_de_ronde_niet(self) -> None:
        with patch(
            "orders.services.credit_refund_sync.reverify_open_credit_refunds",
            side_effect=RuntimeError("Mollie down"),
        ):
            output = self._run_command()
        self.assertIn("skipped=1", output)


class NoOrdersSkipTest(GenerateInvoicesTestBase):
    """Geen orders: skip, next_invoice_date verschoven."""

    def test_skip_when_no_orders(self) -> None:
        output = self._run_command()

        self.assertIn("skipped=1", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 0)
        self.account.refresh_from_db()
        assert self.account.next_invoice_date is not None
        self.assertGreater(self.account.next_invoice_date, date.today())


class DeliveryOrderBillableTest(GenerateInvoicesTestBase):
    """Bezorg-order (pickup_date=None) wordt nu gefactureerd (billable, geen venster)."""

    def test_delivery_order_gets_invoiced(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=None,
            delivery_date=date.today() - timedelta(days=1),
            total=Decimal("30.00"),
            billing_name=self.customer.name,
            billing_email=self.customer.email,
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=6,
            unit_price=Decimal("5.00"),
            total_price=Decimal("30.00"),
            total_tax=Decimal("2.70"),
            tax_rate=Decimal("0.0900"),
        )

        output = self._run_command()

        self.assertIn("created=1", output)
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        self.assertEqual(invoice.orders.count(), 1)


class OldOrderBillableTest(GenerateInvoicesTestBase):
    """Afhaal-order ver vóór elk venster wordt nu gefactureerd (geen period_start-drop)."""

    def test_old_pickup_order_gets_invoiced(self) -> None:
        # Een jaar oude order: viel voorheen buiten period_start, telt nu mee.
        self._create_completed_order(pickup_date=date.today() - timedelta(days=365))

        output = self._run_command()

        self.assertIn("created=1", output)
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        self.assertEqual(invoice.orders.count(), 1)


class CronEnqueueTest(GenerateInvoicesTestBase):
    """Cron persisteert PDF/link en enqueuet de send i.p.v. synchroon te versturen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.auto_send_invoices = True
        self.tenant.save()
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])

    def test_ok_persists_pdf_and_enqueues_invoice_send(self) -> None:
        self._create_completed_order()

        with (
            patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue,
            patch("orders.services.invoice_email._ensure_pdf") as mock_pdf,
            patch("orders.services.invoice_email.create_invoice_payment_link") as mock_link,
            patch("orders.services.invoice_email.send_invoice_email") as mock_sync_send,
        ):
            output = self._run_command()

        self.assertIn("sent=1", output)
        # PDF + betaallink in het cron-pad gepersisteerd (rw container, niet de worker).
        mock_pdf.assert_called_once()
        mock_link.assert_called_once()
        # Geen synchrone factuur-send meer in de cron.
        mock_sync_send.assert_not_called()
        # Precies één enqueue van invoice_send met de juiste payload + idempotency-key.
        mock_enqueue.assert_called_once()
        _args, kwargs = mock_enqueue.call_args
        invoice = Invoice.objects.get(tenant=self.tenant)
        self.assertEqual(kwargs["mail_type"], "invoice_send")
        self.assertEqual(kwargs["context_ids"], {"invoice_id": invoice.id})
        self.assertEqual(kwargs["idempotency_key"], f"invoice-send:{invoice.id}")

    def test_invoice_marked_sent_after_enqueue(self) -> None:
        self._create_completed_order()

        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            patch("orders.services.invoice_email._ensure_pdf"),
            patch("orders.services.invoice_email.create_invoice_payment_link"),
        ):
            self._run_command()

        invoice = Invoice.objects.get(tenant=self.tenant)
        self.assertIsNotNone(invoice.sent_at)

    def test_multiple_invoices_get_increasing_countdown(self) -> None:
        # Tweede klant met een eigen account + billable order.
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="Klant Twee", email="twee@example.com"
        )
        user2 = self._create_user("user_two")
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            auto_send_invoice=True,
            invoice_frequency="weekly",
            next_invoice_date=date.today(),
        )
        self._create_completed_order()
        self._create_completed_order(customer=customer2)

        with (
            patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue,
            patch("orders.services.invoice_email._ensure_pdf"),
            patch("orders.services.invoice_email.create_invoice_payment_link"),
        ):
            self._run_command()

        countdowns = sorted(call.kwargs["countdown"] for call in mock_enqueue.call_args_list)
        self.assertEqual(countdowns, [0.0, 0.5])


class KillSwitchTest(GenerateInvoicesTestBase):
    """INVOICE_SELECTION_LEGACY schakelt tussen billable() en de pre-fix selectie."""

    def _create_delivery_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=None,
            delivery_date=date.today() - timedelta(days=1),
            total=Decimal("30.00"),
            billing_name=self.customer.name,
            billing_email=self.customer.email,
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=6,
            unit_price=Decimal("5.00"),
            total_price=Decimal("30.00"),
            total_tax=Decimal("2.70"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    @override_settings(INVOICE_SELECTION_LEGACY=False)
    def test_default_uses_billable_invoices_delivery_order(self) -> None:
        self._create_delivery_order()

        output = self._run_command()

        self.assertIn("created=1", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)

    @override_settings(INVOICE_SELECTION_LEGACY=True)
    def test_legacy_skips_delivery_order(self) -> None:
        # Pre-fix gedrag: bezorg-order (pickup_date=None) valt buiten period_start.
        self._create_delivery_order()

        output = self._run_command()

        self.assertIn("skipped=1", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 0)


class ErrorPerCustomerTest(GenerateInvoicesTestBase):
    """Fout bij klant A blokkeert klant B niet."""

    def test_error_does_not_block_other_customers(self) -> None:
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="Klant B", email="b@example.com"
        )
        user2 = self._create_user("user_b")
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            invoice_frequency="weekly",
            next_invoice_date=date.today(),
        )
        # Klant A order
        self._create_completed_order()
        # Klant B order
        self._create_completed_order(customer=customer2)

        with patch(
            "orders.management.commands.generate_invoices._process_account",
            side_effect=[Exception("boom"), None],
        ):
            output = self._run_command()

        self.assertIn("errors=1", output)


class MultipleCustomersTest(GenerateInvoicesTestBase):
    """Meerdere klanten correct verwerkt."""

    def test_multiple_customers(self) -> None:
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="Restaurant B", email="b@example.com"
        )
        user2 = self._create_user("user_b2")
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            invoice_frequency="weekly",
            next_invoice_date=date.today(),
        )
        self._create_completed_order()
        self._create_completed_order(customer=customer2)

        output = self._run_command()

        self.assertIn("created=2", output)
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 2)


class DowntimeRecoveryTest(GenerateInvoicesTestBase):
    """Server-downtime inhaalslag: next_invoice_date in het verleden."""

    def test_catchup_after_downtime(self) -> None:
        # Stel next_invoice_date 3 dagen geleden
        self.account.next_invoice_date = date.today() - timedelta(days=3)
        self.account.save(update_fields=["next_invoice_date"])

        self._create_completed_order(pickup_date=date.today() - timedelta(days=2))
        self._create_completed_order(pickup_date=date.today() - timedelta(days=1))

        output = self._run_command()

        self.assertIn("created=1", output)
        invoice = Invoice.objects.filter(tenant=self.tenant).first()
        assert invoice is not None
        # Beide orders op 1 factuur
        self.assertEqual(invoice.orders.count(), 2)

        # Volg-mijn-datum: telt door vanaf de gemiste datum (today-3) + 1 week = today+4,
        # NIET herrekend op de tenant-factuurdag. Inhaal tot in de toekomst.
        self.account.refresh_from_db()
        assert self.account.next_invoice_date is not None
        self.assertEqual(self.account.next_invoice_date, date.today() + timedelta(days=4))


class FollowMyDateRhythmTest(GenerateInvoicesTestBase):
    """Volg-mijn-datum: het ritme telt per interval door vanaf de gekozen datum."""

    def test_normal_run_advances_one_interval_from_chosen_date(self) -> None:
        # next_invoice_date = vandaag (weekly) -> na run exact +7 dagen,
        # NIET de tenant-factuurdag (maandag).
        self.account.next_invoice_date = date.today()
        self.account.save(update_fields=["next_invoice_date"])
        self._create_completed_order()

        self._run_command()

        self.account.refresh_from_db()
        self.assertEqual(self.account.next_invoice_date, date.today() + timedelta(days=7))

    def test_multi_interval_downtime_catches_up_to_future(self) -> None:
        # 20 dagen gemist (weekly): -20 -> -13 -> -6 -> +1; loopt door tot > vandaag.
        self.account.next_invoice_date = date.today() - timedelta(days=20)
        self.account.save(update_fields=["next_invoice_date"])
        self._create_completed_order()

        self._run_command()

        self.account.refresh_from_db()
        self.assertEqual(self.account.next_invoice_date, date.today() + timedelta(days=1))


class IdempotentTest(GenerateInvoicesTestBase):
    """Dubbele run = geen dubbele facturen."""

    def test_idempotent(self) -> None:
        self._create_completed_order()
        self._run_command()
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)

        # Reset next_invoice_date om 2e run te triggeren
        self.account.refresh_from_db()
        self.account.next_invoice_date = date.today()
        self.account.save(update_fields=["next_invoice_date"])

        self._run_command()
        # Nog steeds 1 factuur — orders hebben nu invoice FK
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)


class SummaryEmailTest(GenerateInvoicesTestBase):
    """Samenvatting-email naar bakker."""

    def test_summary_email_sent(self) -> None:
        self._create_completed_order()
        self._run_command()

        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertIn("Facturatie-samenvatting", email.subject)
        self.assertEqual(email.to, ["bakker@test.nl"])
        self.assertIn("Hotel de Zon", email.body)

    @override_settings(SITE_URL="https://dood.example")
    def test_facturen_knop_naar_backoffice_van_tenant(self) -> None:
        """De knop wijst naar de eigen backoffice, niet naar de globale SITE_URL
        (die wees op prod naar een dode host)."""
        self._create_completed_order()
        self._run_command()

        verwacht = f"{self.tenant.get_backoffice_url()}/orders/facturen/"
        self.assertIn(verwacht, mail.outbox[0].body)
        self.assertNotIn("dood.example", mail.outbox[0].body)

    def test_no_summary_when_only_skips(self) -> None:
        # Geen orders, dus alleen skip
        self._run_command()
        self.assertEqual(len(mail.outbox), 0)


class AlertTest(GenerateInvoicesTestBase):
    """Alert bij bel-icoontje voor draft facturen."""

    def test_alert_created_for_drafts(self) -> None:
        self._create_completed_order()
        self._run_command()

        alerts = Alert.objects.filter(tenant=self.tenant, alert_type="invoice_drafts")
        self.assertEqual(alerts.count(), 1)
        alert = alerts.first()
        assert alert is not None
        self.assertIn("klaar om te versturen", alert.title)
        self.assertEqual(alert.link, "/orders/facturen/")

    def test_no_alert_for_auto_send(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.save()
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])
        self._create_completed_order()

        with patch("orders.services.invoice_email.enqueue_invoice_email") as mock_send:
            mock_send.return_value = True
            self._run_command()

        alerts = Alert.objects.filter(tenant=self.tenant, alert_type="invoice_drafts")
        self.assertEqual(alerts.count(), 0)


class TenantFilterTest(GenerateInvoicesTestBase):
    """--tenant flag filtert op specifieke tenant."""

    def test_tenant_filter(self) -> None:
        self._create_completed_order()
        output = self._run_command("--tenant", self.tenant.slug)
        self.assertIn("created=1", output)

    def test_unknown_tenant_slug(self) -> None:
        from django.core.management import call_command

        out = StringIO()
        err = StringIO()
        call_command("generate_invoices", "--tenant", "nonexistent", stdout=out, stderr=err)
        self.assertIn("niet gevonden", err.getvalue())


class AutoSendDecisionTest(GenerateInvoicesTestBase):
    """Cron beslist via should_auto_send en respecteert de verstuur-uitkomst (B1)."""

    def _enable_autosend(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.save(update_fields=["auto_send_invoices"])
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])

    def test_failed_send_not_counted_as_sent(self) -> None:
        """B1-regressie: enqueue_invoice_email False mag NOOIT als sent tellen."""
        self._enable_autosend()
        self._create_completed_order()

        with patch("orders.services.invoice_email.enqueue_invoice_email") as mock_send:
            mock_send.return_value = False
            output = self._run_command()

        mock_send.assert_called_once()
        self.assertIn("sent=0 not_sent=1", output)
        # Factuur bestaat wel: blijft als concept staan om handmatig te versturen.
        self.assertEqual(Invoice.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type="invoice_not_sent").count(), 1
        )

    def test_customer_toggle_off_keeps_draft(self) -> None:
        """Tenant aan maar per-klant uit -> bewust concept, niet verstuurd."""
        self.tenant.auto_send_invoices = True
        self.tenant.save(update_fields=["auto_send_invoices"])
        # self.account.auto_send_invoice blijft default False
        self._create_completed_order()

        with patch("orders.services.invoice_email.enqueue_invoice_email") as mock_send:
            output = self._run_command()

        mock_send.assert_not_called()
        self.assertIn("created=1", output)
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type="invoice_not_sent").count(), 0
        )

    def test_no_email_not_sent_with_reason(self) -> None:
        """Auto-send aan maar geen e-mailadres -> not_sent met reden, niet verstuurd."""
        self._enable_autosend()
        self._create_completed_order(billing_email="")

        with patch("orders.services.invoice_email.enqueue_invoice_email") as mock_send:
            output = self._run_command()

        mock_send.assert_not_called()
        self.assertIn("not_sent=1", output)
        alert = Alert.objects.filter(tenant=self.tenant, alert_type="invoice_not_sent").first()
        assert alert is not None
        self.assertIn("geen e-mailadres", alert.message)


class NotSentAlertTest(GenerateInvoicesTestBase):
    """Melding-per-run: één alert voor alle niet-verstuurde facturen, tenant-scoped."""

    def test_single_alert_for_multiple_not_sent(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.save(update_fields=["auto_send_invoices"])
        self.account.auto_send_invoice = True
        self.account.save(update_fields=["auto_send_invoice"])
        # Tweede klant, ook auto-send aan, ook zonder e-mailadres.
        customer2 = Customer.objects.create(tenant=self.tenant, name="Klant Zonder Mail")
        user2 = self._create_user("user_geen_mail")
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            auto_send_invoice=True,
            invoice_frequency="weekly",
            next_invoice_date=date.today(),
        )
        self._create_completed_order(billing_email="")
        self._create_completed_order(customer=customer2, billing_email="")

        with patch("orders.services.invoice_email.enqueue_invoice_email"):
            output = self._run_command()

        self.assertIn("not_sent=2", output)
        alerts = Alert.objects.filter(tenant=self.tenant, alert_type="invoice_not_sent")
        self.assertEqual(alerts.count(), 1)
        alert = alerts.first()
        assert alert is not None
        self.assertIn("2 facturen niet automatisch verstuurd", alert.title)
        self.assertIn("geen e-mailadres (2)", alert.message)
        self.assertEqual(alert.tenant, self.tenant)
        self.assertEqual(alert.link, "/orders/facturen/")
