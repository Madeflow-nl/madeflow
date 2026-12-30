"""Factuur-status na een incasso (PLAN_HERHALING_INCASSO COMMIT_13).

Twee zusters van het bestaande betaald-pad: betaald via een machtiging, en
teruggeboekt. Allebei met dezelfde boekhoud-sync als de andere betaalwegen,
zodat de administratie niet uit elkaar loopt.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice
from orders.services.invoice_payment_confirm import (
    confirm_invoice_paid_from_mandate,
    reopen_invoice_after_chargeback,
)

VANDAAG = date(2026, 5, 6)


class InvoiceDirectDebitConfirmTests(FrozenTimeMixin, MadeFlowTestCase):
    """Betaald boeken en, bij een terugboeking, weer terugdraaien."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            total_excl_vat=Decimal("48.60"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("48.60"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
        )

    def test_betaald_via_machtiging(self) -> None:
        self.assertEqual(confirm_invoice_paid_from_mandate(self.invoice), "paid")
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)

    def test_tweede_keer_boekt_niet_dubbel(self) -> None:
        confirm_invoice_paid_from_mandate(self.invoice)
        self.assertEqual(confirm_invoice_paid_from_mandate(self.invoice), "already_paid")

    def test_terugboeking_zet_de_factuur_terug_op_open(self) -> None:
        confirm_invoice_paid_from_mandate(self.invoice)

        self.assertEqual(reopen_invoice_after_chargeback(self.invoice), "reopened")

        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        self.assertIsNone(self.invoice.paid_at)

    def test_open_factuur_terugboeken_doet_niets(self) -> None:
        self.assertEqual(reopen_invoice_after_chargeback(self.invoice), "not_paid")
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
