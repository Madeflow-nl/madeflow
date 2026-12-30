"""Tests for CustomerAccount invoice_frequency save logic."""

from __future__ import annotations

from datetime import date

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase


class CustomerAccountFrequencySwitchTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency="monthly",
            next_invoice_date=date(2026, 4, 1),
        )

    def test_switch_monthly_to_weekly_recalculates(self) -> None:
        self.account.invoice_frequency = "weekly"
        self.account.save()
        self.account.refresh_from_db()
        # next_invoice_date should be recalculated (not None, not the old value)
        self.assertIsNotNone(self.account.next_invoice_date)
        self.assertNotEqual(self.account.next_invoice_date, date(2026, 4, 1))

    def test_switch_to_manual_sets_none(self) -> None:
        self.account.invoice_frequency = "manual"
        self.account.save()
        self.account.refresh_from_db()
        self.assertIsNone(self.account.next_invoice_date)

    def test_switch_from_manual_to_weekly_sets_date(self) -> None:
        self.account.invoice_frequency = "manual"
        self.account.next_invoice_date = None
        self.account.save()

        self.account.invoice_frequency = "weekly"
        self.account.save()
        self.account.refresh_from_db()
        self.assertIsNotNone(self.account.next_invoice_date)

    def test_no_change_keeps_date(self) -> None:
        original_date = self.account.next_invoice_date
        self.account.save()
        self.account.refresh_from_db()
        self.assertEqual(self.account.next_invoice_date, original_date)
