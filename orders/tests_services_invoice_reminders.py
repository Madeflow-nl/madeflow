"""Tests voor de beslislaag van de herinneringsladder.

Alle datumlogica draait op ``FrozenTimeMixin``: de treden liggen op exacte
kalenderranden, dus een test die de live klok gebruikt zou een dag naast de
rand kunnen landen.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.models.activity import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice
from orders.services.invoice_reminders import (
    ReminderDecision,
    next_reminder_stage,
    next_step,
    reminder_decision,
    reminder_subject,
    send_reminder,
)


class ReminderDecisionTests(FrozenTimeMixin, MadeFlowTestCase):
    """Elke tak van ``reminder_decision`` op zijn eigen rand."""

    def setUp(self) -> None:
        super().setUp()
        self.today = self.FIXED_NOW.date()
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW) - timedelta(
            days=90
        )
        self.tenant.reminder_1_days_after_due = 1
        self.tenant.reminder_2_days_after_r1 = 14
        self.tenant.dunning_days_after_r2 = 7
        self.tenant.save()

    def _invoice(self, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": "TST-2026-0001",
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

    def _decide(self, invoice: Invoice, today: date | None = None) -> ReminderDecision:
        return reminder_decision(invoice, self.tenant, today or self.today)

    # --- Poort 1: de automaat zelf ---------------------------------------

    def test_disabled_tenant_never_sends(self) -> None:
        self.tenant.payment_reminders_enabled_at = None
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        invoice = self._invoice()
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_DISABLED)

    # --- Poort 2: factuur onbruikbaar voor de ladder ----------------------

    def test_paid_invoice_skipped(self) -> None:
        invoice = self._invoice(is_paid=True, paid_at=timezone.now())
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_PAID)

    def test_credit_note_skipped(self) -> None:
        invoice = self._invoice(is_credit_note=True)
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_CREDIT_NOTE)

    def test_draft_invoice_skipped(self) -> None:
        """Nooit verstuurd = de klant weet van niets; herinneren is onzin."""
        invoice = self._invoice(sent_at=None)
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_DRAFT)

    # --- Poort 3: geen inhaalgolf bij aanzetten ---------------------------

    def test_due_before_activation_skipped(self) -> None:
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW)
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        invoice = self._invoice(due_date=self.today - timedelta(days=1))
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_BEFORE_ACTIVATION)

    def test_due_on_activation_day_included(self) -> None:
        """Rand: vervaldatum gelijk aan de activeringsdag telt wél mee."""
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW)
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        invoice = self._invoice(due_date=self.today)
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

    # --- Poort 4: bereikbaarheid ------------------------------------------

    def test_missing_email_skipped(self) -> None:
        invoice = self._invoice(recipient_snapshot={"person": "Test Klant", "email": ""})
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NO_EMAIL)

    def test_empty_snapshot_skipped(self) -> None:
        invoice = self._invoice(recipient_snapshot={})
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NO_EMAIL)

    # --- Poort 5: einde van de ladder -------------------------------------

    def test_dunning_already_staged_skipped(self) -> None:
        invoice = self._invoice(reminder_count=2, dunning_ready_at=timezone.now())
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_DUNNING_DONE)

    def test_dunning_already_sent_skipped(self) -> None:
        invoice = self._invoice(reminder_count=2, dunning_sent_at=timezone.now())
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_DUNNING_DONE)

    # --- Trede 1 ----------------------------------------------------------

    def test_r1_not_on_due_date(self) -> None:
        invoice = self._invoice(due_date=self.today)
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

    def test_r1_on_day_after_due(self) -> None:
        invoice = self._invoice(due_date=self.today - timedelta(days=1))
        self.assertEqual(self._decide(invoice), ReminderDecision.SEND_R1)

    def test_r1_still_sent_when_run_was_missed(self) -> None:
        """Een gemiste cron-dag haalt de trede in, hij vervalt niet."""
        invoice = self._invoice(due_date=self.today - timedelta(days=10))
        self.assertEqual(self._decide(invoice), ReminderDecision.SEND_R1)

    def test_r1_respects_tenant_schedule(self) -> None:
        self.tenant.reminder_1_days_after_due = 5
        self.tenant.save(update_fields=["reminder_1_days_after_due"])
        invoice = self._invoice(due_date=self.today - timedelta(days=4))
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

        invoice.due_date = self.today - timedelta(days=5)
        self.assertEqual(self._decide(invoice), ReminderDecision.SEND_R1)

    # --- Trede 2 ----------------------------------------------------------

    def test_r2_one_day_early(self) -> None:
        invoice = self._invoice(
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=13),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

    def test_r2_on_the_edge(self) -> None:
        invoice = self._invoice(
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=14),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.SEND_R2)

    def test_r2_anchors_on_actual_send_date_not_due_date(self) -> None:
        """Een late handmatige 1e herinnering schuift de 2e mee op."""
        invoice = self._invoice(
            due_date=self.today - timedelta(days=60),
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=2),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

    def test_r2_without_send_date_skipped(self) -> None:
        """Teller zonder anker: fail-closed, geen gok met een echte klantmail."""
        invoice = self._invoice(reminder_count=1, last_reminder_sent_at=None)
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_MISSING_REMINDER_DATE)

    # --- Aanmaning --------------------------------------------------------

    def test_dunning_one_day_early(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=6),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_NOT_DUE_YET)

    def test_dunning_on_the_edge(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.STAGE_DUNNING)

    def test_higher_counter_still_stages_dunning(self) -> None:
        """Handmatig doorgetelde facturen belanden op het aanmaning-spoor, niet
        op een niet-bestaande derde trede."""
        invoice = self._invoice(
            reminder_count=5,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=7),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.STAGE_DUNNING)

    # --- Precedentie ------------------------------------------------------

    def test_paid_wins_over_ready_to_send(self) -> None:
        """Betaald slaat elke trede, ook als de timing zegt 'nu versturen'."""
        invoice = self._invoice(
            due_date=self.today - timedelta(days=30),
            is_paid=True,
            paid_at=timezone.now(),
        )
        self.assertEqual(self._decide(invoice), ReminderDecision.SKIP_PAID)


class SendReminderTests(FrozenTimeMixin, MadeFlowTestCase):
    """Het verzendpad: één route voor knop en cron, via de mail-queue."""

    def setUp(self) -> None:
        super().setUp()
        self.today = self.FIXED_NOW.date()
        self.invoice = Invoice.objects.create(
            invoice_number="TST-2026-0009",
            tenant=self.tenant,
            invoice_date=self.today - timedelta(days=30),
            due_date=self.today - timedelta(days=16),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={"person": "Jan Bakker", "email": "jan@example.com"},
            sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=30),
        )

    def test_first_reminder_enqueues_and_books(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            result = send_reminder(self.invoice, 1)

        self.assertTrue(result)
        _args, kwargs = mock_enqueue.call_args
        self.assertEqual(kwargs["mail_type"], "invoice_reminder")
        self.assertEqual(kwargs["recipient"], "jan@example.com")
        self.assertEqual(
            kwargs["context_ids"], {"invoice_id": self.invoice.pk, "reminder_stage": 1}
        )

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.reminder_count, 1)
        self.assertIsNotNone(self.invoice.last_reminder_sent_at)

    def test_idempotency_key_anchors_on_counter(self) -> None:
        """Dezelfde stand = dezelfde sleutel, dus een dubbele run gaat niet mee."""
        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            send_reminder(self.invoice, 1)
        first_key = mock_enqueue.call_args.kwargs["idempotency_key"]
        self.assertEqual(first_key, f"invoice-reminder:{self.invoice.pk}:0")

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            send_reminder(self.invoice, 2)
        self.assertEqual(
            mock_enqueue.call_args.kwargs["idempotency_key"],
            f"invoice-reminder:{self.invoice.pk}:1",
        )

    def test_counter_is_a_real_int_after_send(self) -> None:
        """Na de F-expressie moet de caller met een getal verder kunnen."""
        with patch("notifications.email_queue.enqueue.enqueue"):
            send_reminder(self.invoice, 1)
        self.assertIsInstance(self.invoice.reminder_count, int)
        self.assertEqual(self.invoice.reminder_count, 1)

    def test_dunning_books_its_own_timestamp(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            result = send_reminder(self.invoice, 3)

        self.assertTrue(result)
        self.assertEqual(
            mock_enqueue.call_args.kwargs["idempotency_key"],
            f"invoice-dunning:{self.invoice.pk}",
        )
        self.invoice.refresh_from_db()
        self.assertIsNotNone(self.invoice.dunning_sent_at)
        self.assertEqual(self.invoice.reminder_count, 0)

    def test_no_recipient_sends_nothing(self) -> None:
        self.invoice.recipient_snapshot = {"person": "Jan"}
        self.invoice.save(update_fields=["recipient_snapshot"])

        with patch("notifications.email_queue.enqueue.enqueue") as mock_enqueue:
            result = send_reminder(self.invoice, 1)

        self.assertFalse(result)
        mock_enqueue.assert_not_called()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.reminder_count, 0)

    def test_broker_failure_leaves_counters_untouched(self) -> None:
        """Niets verstuurd betekent ook: niets geboekt, zodat de trede terugkomt."""
        with patch(
            "notifications.email_queue.enqueue.enqueue", side_effect=RuntimeError("broker down")
        ):
            result = send_reminder(self.invoice, 1)

        self.assertFalse(result)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.reminder_count, 0)
        self.assertIsNone(self.invoice.last_reminder_sent_at)

    def test_unknown_stage_rejected(self) -> None:
        with self.assertRaises(ValueError):
            send_reminder(self.invoice, 4)

    def test_next_stage_caps_at_two(self) -> None:
        self.assertEqual(next_reminder_stage(self.invoice), 1)
        self.invoice.reminder_count = 1
        self.assertEqual(next_reminder_stage(self.invoice), 2)
        self.invoice.reminder_count = 7
        self.assertEqual(next_reminder_stage(self.invoice), 2)

    def test_subjects_rise_in_urgency(self) -> None:
        self.assertEqual(
            reminder_subject(self.invoice, 1), "Betalingsherinnering factuur TST-2026-0009"
        )
        self.assertEqual(
            reminder_subject(self.invoice, 2), "Tweede betalingsherinnering factuur TST-2026-0009"
        )
        self.assertEqual(reminder_subject(self.invoice, 3), "Aanmaning factuur TST-2026-0009")

    def test_send_is_logged_in_the_audit_trail(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            send_reminder(self.invoice, 1)

        entry = ActivityLog.objects.filter(
            tenant=self.tenant, action="invoice_reminder_sent"
        ).first()
        assert entry is not None
        self.assertEqual(entry.target_label, self.invoice.invoice_number)
        self.assertIsNone(entry.actor)

    def test_dunning_gets_its_own_audit_action(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            send_reminder(self.invoice, 3, actor=self.user)

        entry = ActivityLog.objects.filter(
            tenant=self.tenant, action="invoice_dunning_sent"
        ).first()
        assert entry is not None
        self.assertEqual(entry.actor, self.user)


class NextStepTests(FrozenTimeMixin, MadeFlowTestCase):
    """De klok-chip in de lijst moet dezelfde datum beloven als de cron doet."""

    def setUp(self) -> None:
        super().setUp()
        self.today = self.FIXED_NOW.date()
        self.tenant.payment_reminders_enabled_at = timezone.make_aware(self.FIXED_NOW) - timedelta(
            days=90
        )
        self.tenant.reminder_1_days_after_due = 1
        self.tenant.reminder_2_days_after_r1 = 14
        self.tenant.dunning_days_after_r2 = 7
        self.tenant.save()

    def _invoice(self, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": "TST-2026-0001",
            "tenant": self.tenant,
            "invoice_date": self.today - timedelta(days=10),
            "due_date": self.today + timedelta(days=4),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "line_items": [],
            "vat_breakdown": [],
            "recipient_snapshot": {"person": "Test Klant", "email": "klant@example.com"},
            "sent_at": timezone.make_aware(self.FIXED_NOW) - timedelta(days=10),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def test_first_reminder_is_announced_with_its_date(self) -> None:
        invoice = self._invoice(due_date=self.today + timedelta(days=4))
        step = next_step(invoice, self.tenant, self.today)
        assert step is not None
        self.assertEqual(step.label, "1e herinnering")
        self.assertEqual(step.on, self.today + timedelta(days=5))

    def test_second_reminder_counts_from_actual_send_date(self) -> None:
        invoice = self._invoice(
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=2),
        )
        step = next_step(invoice, self.tenant, self.today)
        assert step is not None
        self.assertEqual(step.label, "2e herinnering")
        self.assertEqual(step.on, self.today + timedelta(days=12))

    def test_dunning_step_is_announced(self) -> None:
        invoice = self._invoice(
            reminder_count=2,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=3),
        )
        step = next_step(invoice, self.tenant, self.today)
        assert step is not None
        self.assertEqual(step.label, "aanmaning klaarzetten")
        self.assertEqual(step.on, self.today + timedelta(days=4))

    def test_step_due_today_has_no_date(self) -> None:
        """Vandaag aan de beurt: geen datum, want de cron doet 'm nu."""
        invoice = self._invoice(due_date=self.today - timedelta(days=1))
        step = next_step(invoice, self.tenant, self.today)
        assert step is not None
        self.assertEqual(step.label, "1e herinnering")
        self.assertIsNone(step.on)

    def test_paid_invoice_has_no_next_step(self) -> None:
        invoice = self._invoice(is_paid=True, paid_at=timezone.now())
        self.assertIsNone(next_step(invoice, self.tenant, self.today))

    def test_disabled_tenant_has_no_next_step(self) -> None:
        self.tenant.payment_reminders_enabled_at = None
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        invoice = self._invoice()
        self.assertIsNone(next_step(invoice, self.tenant, self.today))

    def test_staged_dunning_ends_the_ladder(self) -> None:
        invoice = self._invoice(reminder_count=2, dunning_ready_at=timezone.now())
        self.assertIsNone(next_step(invoice, self.tenant, self.today))

    def test_step_matches_what_the_cron_will_do(self) -> None:
        """Op de aangekondigde datum zegt de beslislaag daadwerkelijk 'versturen'."""
        invoice = self._invoice(due_date=self.today + timedelta(days=4))
        step = next_step(invoice, self.tenant, self.today)
        assert step is not None and step.on is not None
        self.assertEqual(reminder_decision(invoice, self.tenant, step.on), ReminderDecision.SEND_R1)
