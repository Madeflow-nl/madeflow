"""Tests: een terugstorting die nog onderweg is telt aan de kassa als teruggegeven."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from core.test_base import MadeFlowTestCase
from kassa.services.afhaal_edit import AfhaalEditError, record_pickup_cash_refund
from kassa.tests_services_afhaal_edit import _prepaid_lowered_order
from orders.models import Order
from payments.models import Refund


class RefundUnderwayTests(MadeFlowTestCase):
    """Online 10,00 betaald, verlaagd naar 6,00, en de 4,00 is al via Mollie teruggestort."""

    def setUp(self) -> None:
        super().setUp()
        self.order = _prepaid_lowered_order(self.tenant, self.customer, total="6.00", paid="10.00")
        self.refund = Refund.objects.create(
            payment=self.order.payments.get(),
            mollie_refund_id="re_onderweg",
            amount=Decimal("4.00"),
            status=Refund.STATUS_PROCESSING,
            reason="verschil",
        )

    def _order(self) -> Order:
        return Order.objects.get(pk=self.order.pk)

    def test_kassa_biedt_het_bedrag_niet_nog_eens_aan(self) -> None:
        order = self._order()
        self.assertEqual(order.amount_refund_reserved, Decimal("4.00"))
        self.assertEqual(order.refund_due, Decimal("0.00"))
        self.assertEqual(order.amount_refunded, Decimal("0.00"))

    def test_contant_terug_wordt_geweigerd(self) -> None:
        with self.assertRaises(AfhaalEditError):
            record_pickup_cash_refund(
                tenant=self.tenant,
                order_id=self.order.pk,
                expected_refund=Decimal("4.00"),
                idempotency_key=uuid4(),
                actor=self.user,
            )
        self.assertEqual(Refund.objects.filter(payment__order=self.order).count(), 1)

    def test_mislukte_of_geannuleerde_terugstorting_staat_weer_open(self) -> None:
        for status in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED):
            with self.subTest(status=status):
                self.refund.status = status
                self.refund.save(update_fields=["status"])
                self.assertEqual(self._order().refund_due, Decimal("4.00"))
