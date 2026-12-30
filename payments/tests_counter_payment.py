"""Tests voor record_counter_payment (contant/pin vastleggen aan de toonbank)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.counter_payment_service import CounterPaymentError, record_counter_payment
from payments.models import Payment


class RecordCounterPaymentTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            payment_method="not_paid",
        )

    def test_records_contant(self) -> None:
        payment = record_counter_payment(
            order=self.order, method="contant", amount=Decimal("12.50")
        )
        self.assertEqual(payment.method, "contant")
        self.assertEqual(payment.status, "paid")
        self.assertIsNotNone(payment.paid_at)
        self.assertIsNone(payment.mollie_payment_id)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "contant")

    def test_records_pin(self) -> None:
        payment = record_counter_payment(order=self.order, method="pin", amount=Decimal("12.50"))
        self.assertEqual(payment.method, "pin")
        self.assertEqual(payment.status, "paid")
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "pin")

    def test_amount_mismatch_raises_and_saves_nothing(self) -> None:
        with self.assertRaises(CounterPaymentError):
            record_counter_payment(order=self.order, method="pin", amount=Decimal("10.00"))
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 0)
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_method, "not_paid")

    def test_invalid_method_raises_and_saves_nothing(self) -> None:
        with self.assertRaises(CounterPaymentError):
            record_counter_payment(order=self.order, method="bitcoin", amount=Decimal("12.50"))
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 0)

    def test_idempotent_no_duplicate_payment(self) -> None:
        first = record_counter_payment(order=self.order, method="contant", amount=Decimal("12.50"))
        second = record_counter_payment(order=self.order, method="contant", amount=Decimal("12.50"))
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
