"""Herverificatie en de herinneringsladder (PLAN_HERHALING_INCASSO COMMIT_14).

Twee vangnetten rond een afschrijving die blijft hangen: het systeem vraagt zelf
na bij Mollie, en de herinneringsladder houdt zijn mond zolang het geld onderweg
is.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice, Order
from orders.services.invoice_reminders import ReminderDecision, reminder_decision
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import (
    has_pending_direct_debit,
    reverify_pending_mandate_payments,
)

_SERVICE = "payments.services.PaymentService"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
VANDAAG = date(2026, 5, 6)


class ReverifyPendingMandatePaymentsTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een gemiste webhook wordt zelf nagevraagd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("20.00"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            invoice=self.invoice,
        )

    def _payment(self, *, dagen_oud: int) -> Payment:
        payment = Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("20.00"),
            status="pending",
            mollie_payment_id=f"tr_pending{dagen_oud}",
        )
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(days=dagen_oud)
        )
        return payment

    def test_betaling_van_gisteren_wordt_nagevraagd(self) -> None:
        payment = self._payment(dagen_oud=2)
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            mollie = MagicMock()
            mollie.status = "paid"
            mollie.has_chargebacks.return_value = False
            service.client.payments.get.return_value = mollie
            mock_cls.return_value = service
            aantal = reverify_pending_mandate_payments(self.tenant)

        self.assertEqual(aantal, 1)
        payment.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertTrue(self.invoice.is_paid)

    def test_verse_betaling_wordt_met_rust_gelaten(self) -> None:
        """De webhook krijgt eerst een dag de tijd."""
        self._payment(dagen_oud=0)
        with patch(_SERVICE) as mock_cls:
            aantal = reverify_pending_mandate_payments(self.tenant)
        self.assertEqual(aantal, 0)
        mock_cls.assert_not_called()

    def test_afgeronde_betaling_wordt_niet_nagevraagd(self) -> None:
        payment = self._payment(dagen_oud=2)
        payment.status = "paid"
        payment.save(update_fields=["status"])
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(reverify_pending_mandate_payments(self.tenant), 0)
        mock_cls.assert_not_called()


class ReminderLadderDirectDebitTests(FrozenTimeMixin, MadeFlowTestCase):
    """Zolang het geld onderweg is, houdt de ladder zijn mond."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.payment_reminders_enabled_at = timezone.now() - timedelta(days=30)
        self.tenant.save(update_fields=["payment_reminders_enabled_at"])
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0002",
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("20.00"),
            invoice_date=VANDAAG - timedelta(days=20),
            due_date=VANDAAG - timedelta(days=6),
            sent_at=timezone.now() - timedelta(days=20),
            recipient_snapshot={"email": "marieke@example.com"},
        )

    def test_lopende_incasso_slaat_de_herinnering_over(self) -> None:
        beslissing = reminder_decision(
            self.invoice, self.tenant, VANDAAG, direct_debit_pending=True
        )
        self.assertEqual(beslissing, ReminderDecision.SKIP_DIRECT_DEBIT_PENDING)

    def test_zonder_lopende_incasso_loopt_de_ladder_gewoon(self) -> None:
        beslissing = reminder_decision(self.invoice, self.tenant, VANDAAG)
        self.assertNotEqual(beslissing, ReminderDecision.SKIP_DIRECT_DEBIT_PENDING)


class PendingDirectDebitPredicateTests(FrozenTimeMixin, MadeFlowTestCase):
    """Alleen een echte incasso-betaling telt als "incasso onderweg"."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0009",
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("20.00"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
        )

    def test_incasso_betaling_telt(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("20.00"),
            status="pending",
            mollie_payment_id="tr_incasso",
            direct_debit_mandate=mandate,
        )
        self.assertTrue(has_pending_direct_debit(self.invoice))

    def test_betaling_zonder_machtiging_telt_niet(self) -> None:
        """De FK is het harde onderscheid, niet het Mollie-id."""
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("20.00"),
            status="pending",
            mollie_payment_id="tr_los",
        )
        self.assertFalse(has_pending_direct_debit(self.invoice))

    def test_bitcoin_betaling_telt_niet(self) -> None:
        """Misbruikscenario: een bakkerij zonder incasso zag anders "INC" staan."""
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("20.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="btc_1",
        )
        self.assertFalse(has_pending_direct_debit(self.invoice))

    def test_afgeronde_incasso_telt_niet(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_klaar",
        )
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("20.00"),
            status="paid",
            mollie_payment_id="tr_klaar",
            direct_debit_mandate=mandate,
        )
        self.assertFalse(has_pending_direct_debit(self.invoice))
