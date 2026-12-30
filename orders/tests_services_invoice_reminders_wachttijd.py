"""Tests: herinneringen wachten extra bij een pakket dat betaald per bank meldt (COMMIT_15b)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.invoice_reminders import (
    ReminderDecision,
    accounting_wait_days,
    next_step,
    reminder_decision,
)


class WachttijdTests(FrozenTimeMixin, MadeFlowTestCase):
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
            "invoice_date": self.today - timedelta(days=20),
            "due_date": self.today - timedelta(days=3),
            "total_excl_vat": Decimal("100.00"),
            "total_vat": Decimal("9.00"),
            "total_incl_vat": Decimal("109.00"),
            "line_items": [],
            "vat_breakdown": [],
            "recipient_snapshot": {"person": "Klant", "email": "klant@example.com"},
            "sent_at": timezone.make_aware(self.FIXED_NOW) - timedelta(days=20),
        }
        return Invoice.objects.create(**(defaults | kwargs))

    def test_eerste_herinnering_wacht_de_extra_dagen(self) -> None:
        # Vervallen 3 dagen geleden, trede 1 na 1 dag: zonder wachttijd nu aan de beurt.
        invoice = self._invoice()
        self.assertEqual(
            reminder_decision(invoice, self.tenant, self.today), ReminderDecision.SEND_R1
        )
        self.assertEqual(
            reminder_decision(invoice, self.tenant, self.today, wait_days=5),
            ReminderDecision.SKIP_WAITING_FOR_ACCOUNTING,
        )
        later = self.today + timedelta(days=3)
        self.assertEqual(
            reminder_decision(invoice, self.tenant, later, wait_days=5), ReminderDecision.SEND_R1
        )

    def test_tweede_herinnering_en_aanmaning_wachten_ook(self) -> None:
        invoice = self._invoice(
            reminder_count=1,
            last_reminder_sent_at=timezone.make_aware(self.FIXED_NOW) - timedelta(days=15),
        )
        self.assertEqual(
            reminder_decision(invoice, self.tenant, self.today, wait_days=5),
            ReminderDecision.SKIP_WAITING_FOR_ACCOUNTING,
        )

    def test_niet_vervallen_blijft_niet_vervallen(self) -> None:
        invoice = self._invoice(due_date=self.today + timedelta(days=2))
        self.assertEqual(
            reminder_decision(invoice, self.tenant, self.today, wait_days=5),
            ReminderDecision.SKIP_NOT_DUE_YET,
        )

    def test_klok_chip_belooft_de_datum_met_wachttijd(self) -> None:
        invoice = self._invoice()
        step = next_step(invoice, self.tenant, self.today, wait_days=5)
        assert step is not None
        self.assertEqual(step.on, self.today - timedelta(days=2) + timedelta(days=5))

    @override_settings(ACCOUNTING_PAID_WAIT_DAYS=5)
    def test_wachttijd_alleen_bij_een_pakket_dat_betaald_per_bank_meldt(self) -> None:
        self.assertEqual(accounting_wait_days(self.tenant), 0)
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        self.tenant.refresh_from_db()
        self.assertEqual(accounting_wait_days(self.tenant), 0)
        config.provider = "exact"
        config.save(update_fields=["provider"])
        self.tenant.refresh_from_db()
        self.assertEqual(accounting_wait_days(self.tenant), 5)
        config.is_active = False
        config.save(update_fields=["is_active"])
        self.tenant.refresh_from_db()
        self.assertEqual(accounting_wait_days(self.tenant), 0)
