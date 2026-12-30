"""Tests voor het cron-commando send_invoice_reminders.

De beslissing zelf is getest in ``tests_services_invoice_reminders``; hier gaat
het om de loop eromheen: per-tenant-gate, dry-run, fail-safe per factuur, en de
gebundelde melding in de bel. Datumlogica via ``FrozenTimeMixin`` omdat de
treden op exacte kalenderranden liggen.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice


class SendInvoiceRemindersTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.today = self.FIXED_NOW.date()
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW) - timedelta(
            days=90
        )
        self.tenant.reminder_1_days_after_due = 1
        self.tenant.reminder_2_days_after_r1 = 14
        self.tenant.dunning_days_after_r2 = 7
        self.tenant.is_demo = False
        self.tenant.save()

    def _invoice(self, number: str = "TST-2026-0001", **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": self.tenant,
            "invoice_date": self.today - timedelta(days=30),
            "due_date": self.today - timedelta(days=16),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "line_items": [],
            "vat_breakdown": [],
            "recipient_snapshot": {"person": "Test Klant", "email": "klant@example.com"},
            "sent_at": timezone.make_aware(self.FIXED_NOW) - timedelta(days=30),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _run(self, **opts: Any) -> str:
        out = StringIO()
        call_command("send_invoice_reminders", tenant=self.tenant.slug, stdout=out, **opts)
        return out.getvalue()

    # --- Poort: automaat uit ----------------------------------------------

    def test_disabled_tenant_sends_nothing(self) -> None:
        self.tenant.payment_reminders_enabled_at = None
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        invoice = self._invoice()

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            self._run()

        mock_enqueue.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(invoice.reminder_count, 0)
        self.assertFalse(Alert.objects.filter(tenant=self.tenant).exists())

    # --- Verzenden ---------------------------------------------------------

    def test_sends_first_reminder(self) -> None:
        invoice = self._invoice()

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            output = self._run()

        self.assertEqual(mock_enqueue.call_args.kwargs["context_ids"]["reminder_stage"], 1)
        invoice.refresh_from_db()
        self.assertEqual(invoice.reminder_count, 1)
        self.assertIn("sent=1", output)

    def test_sends_second_reminder_when_due(self) -> None:
        invoice = self._invoice(
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=14),
        )

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            self._run()

        self.assertEqual(mock_enqueue.call_args.kwargs["context_ids"]["reminder_stage"], 2)
        invoice.refresh_from_db()
        self.assertEqual(invoice.reminder_count, 2)

    def test_paid_invoice_is_never_reminded(self) -> None:
        self._invoice(is_paid=True, paid_at=timezone.now())

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            self._run()

        mock_enqueue.assert_not_called()

    def test_invoice_due_before_activation_is_skipped(self) -> None:
        """Aanzetten stuurt geen golf mails naar bestaande achterstanden."""
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW)
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        self._invoice(due_date=self.today - timedelta(days=40))

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            self._run()

        mock_enqueue.assert_not_called()

    # --- Aanmaning klaarzetten --------------------------------------------

    def test_stages_dunning_without_sending(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            output = self._run()

        mock_enqueue.assert_not_called()
        invoice.refresh_from_db()
        self.assertIsNotNone(invoice.dunning_ready_at)
        self.assertIsNone(invoice.dunning_sent_at)
        self.assertIn("dunning=1", output)

    def test_staged_dunning_is_not_restaged_next_run(self) -> None:
        self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )
        with patch("notifications.email_queue.enqueue.enqueue"):
            self._run()
        Alert.objects.all().delete()

        with patch("notifications.email_queue.enqueue.enqueue"):
            output = self._run()

        self.assertIn("dunning=0", output)

    # --- Dry-run -----------------------------------------------------------

    def test_dry_run_changes_nothing(self) -> None:
        invoice = self._invoice()

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            output = self._run(dry_run=True)

        mock_enqueue.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(invoice.reminder_count, 0)
        self.assertIsNone(invoice.last_reminder_sent_at)
        self.assertFalse(Alert.objects.filter(tenant=self.tenant).exists())
        self.assertIn("sent=1", output)
        self.assertIn("dry-run", output)

    def test_dry_run_does_not_stage_dunning(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )

        self._run(dry_run=True)

        invoice.refresh_from_db()
        self.assertIsNone(invoice.dunning_ready_at)

    # --- Fail-safe ---------------------------------------------------------

    def test_one_broken_invoice_does_not_stop_the_run(self) -> None:
        self._invoice("TST-2026-0001")
        self._invoice("TST-2026-0002")

        calls: list[Any] = []

        def flaky(*args: Any, **kwargs: Any) -> None:
            calls.append(kwargs)
            if len(calls) == 1:
                raise RuntimeError("kapotte factuur")

        with patch("notifications.email_queue.enqueue.enqueue", side_effect=flaky):
            output = self._run()

        self.assertEqual(len(calls), 2)
        self.assertIn("sent=1", output)

    def test_missing_email_is_reported_not_crashed(self) -> None:
        self._invoice(recipient_snapshot={"person": "Test Klant", "email": ""})

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            output = self._run()

        mock_enqueue.assert_not_called()
        self.assertIn("not_reminded=1", output)

    # --- Melding in de bel -------------------------------------------------

    def test_bundled_alert_per_run(self) -> None:
        self._invoice("TST-2026-0001")
        self._invoice("TST-2026-0002")
        self._invoice("TST-2026-0003", recipient_snapshot={"person": "X", "email": ""})

        with patch("notifications.email_queue.enqueue.enqueue"):
            self._run()

        alerts = Alert.objects.filter(tenant=self.tenant, alert_type="payment_reminders_run")
        self.assertEqual(alerts.count(), 1, "één gebundelde melding, niet één per factuur")
        alert = alerts.first()
        assert alert is not None
        self.assertIn("2 herinneringen verstuurd", alert.title)
        self.assertIn("geen e-mailadres", alert.message)
        self.assertEqual(alert.link, "/orders/facturen/")

    def test_alert_is_dismissible(self) -> None:
        """Keuze 5: een verslag van vanochtend, geen open toestand."""
        from alerts.services import AlertService

        self.assertTrue(AlertService.is_dismissible("payment_reminders_run"))

    def test_quiet_run_makes_no_alert(self) -> None:
        self._invoice(due_date=self.today)  # nog niet over datum

        with patch("notifications.email_queue.enqueue.enqueue"):
            self._run()

        self.assertFalse(
            Alert.objects.filter(tenant=self.tenant, alert_type="payment_reminders_run").exists()
        )

    def test_dunning_alert_says_it_needs_a_human(self) -> None:
        self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )

        with patch("notifications.email_queue.enqueue.enqueue"):
            self._run()

        alert = Alert.objects.filter(tenant=self.tenant, alert_type="payment_reminders_run").first()
        assert alert is not None
        self.assertIn("aanmaning-fase", alert.title)
        self.assertIn("verstuur hem zelf", alert.message)

    # --- Tenant-afbakening -------------------------------------------------

    def test_other_tenant_is_not_touched(self) -> None:
        """Tenant-isolatie: een run voor tenant A raakt facturen van B niet."""
        other = Tenant.objects.create(
            name="Andere Bakker",
            slug="andere-bakker",
            domain="andere.test",
            payment_reminders_enabled_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=90),
        )
        other_invoice = Invoice.objects.create(
            invoice_number="AND-2026-0001",
            tenant=other,
            invoice_date=self.today - timedelta(days=30),
            due_date=self.today - timedelta(days=16),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("4.50"),
            total_incl_vat=Decimal("54.50"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"person": "Andere Klant", "email": "ander@example.com"},
            sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=30),
        )
        self._invoice()

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            self._run()

        self.assertEqual(mock_enqueue.call_count, 1)
        other_invoice.refresh_from_db()
        self.assertEqual(other_invoice.reminder_count, 0)

    def test_demo_tenant_excluded_from_full_run(self) -> None:
        """Zonder --tenant loopt de run over de niet-demo tenants."""
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self._invoice()

        out = StringIO()
        with (
            patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue,
            patch("core.utils.get_non_demo_tenants") as mock_tenants,
        ):
            mock_tenants.return_value = Tenant.objects.none()
            call_command("send_invoice_reminders", stdout=out)

        mock_tenants.assert_called_once()
        mock_enqueue.assert_not_called()
