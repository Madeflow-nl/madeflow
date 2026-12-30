"""Tests voor de EUR 0-order-hardening (PLAN_NULEURO_ORDER_HARDENING COMMIT_1).

Dekt de engine-laag:

- De betaal-guard ``_guard_pending_to_processing`` laat een EUR 0-order door
  naar ``processing`` (geen betaling nodig), terwijl een EUR > 0-order zonder
  betaalde payment geblokkeerd blijft (bestaand gedrag ongemoeid).
- De ``settle_zero_amount_order``-helper zet een EUR 0-order op ``processing``
  via de bestaande transitie en is idempotent bij herhaling.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderStatusLog
from orders.services.order_creation_flow import settle_zero_amount_order
from orders.services.order_status import InvalidTransitionError, OrderStatusService


class ZeroAmountGuardTests(MadeFlowTestCase):
    """De EUR 0-uitzondering in ``_guard_pending_to_processing``."""

    def setUp(self) -> None:
        super().setUp()
        self.service = OrderStatusService()

    def _order(self, total: Decimal, payment_method: str = "mollie") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method=payment_method,
            order_date=timezone.now(),
            total=total,
        )

    def test_zero_amount_mollie_order_may_transition(self) -> None:
        """Een EUR 0 mollie-order mag pending -> processing zonder betaling."""
        order = self._order(Decimal("0.00"))

        with (
            patch.object(OrderStatusService, "_send_processing_emails"),
            patch.object(OrderStatusService, "_auto_create_invoice"),
        ):
            result = self.service.transition(order, "processing")

        self.assertEqual(result.status, "processing")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_positive_amount_mollie_order_without_payment_stays_blocked(self) -> None:
        """Een EUR > 0 mollie-order zonder betaalde payment blijft geblokkeerd."""
        order = self._order(Decimal("10.00"))

        with self.assertRaises(InvalidTransitionError) as ctx:
            self.service.transition(order, "processing")

        self.assertIn("no paid payment", str(ctx.exception))
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")


class SettleZeroAmountOrderTests(MadeFlowTestCase):
    """De ``settle_zero_amount_order``-helper (transitie + idempotentie)."""

    def _order(self, total: Decimal, payment_method: str = "mollie") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method=payment_method,
            order_date=timezone.now(),
            total=total,
        )

    def test_settle_sets_zero_order_to_processing(self) -> None:
        """De helper zet een EUR 0-order via de transitie op processing."""
        order = self._order(Decimal("0.00"))

        with (
            patch.object(OrderStatusService, "_send_processing_emails"),
            patch.object(OrderStatusService, "_auto_create_invoice"),
        ):
            settle_zero_amount_order(order)

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        logs = OrderStatusLog.objects.filter(
            order=order, old_status="pending", new_status="processing"
        )
        self.assertEqual(logs.count(), 1)
        log = logs.first()
        assert log is not None
        self.assertEqual(log.via, "system")

    def test_settle_is_idempotent_on_repeat(self) -> None:
        """Een tweede settle is een no-op: geen tweede transitie of log."""
        order = self._order(Decimal("0.00"))

        with (
            patch.object(OrderStatusService, "_send_processing_emails"),
            patch.object(OrderStatusService, "_auto_create_invoice"),
        ):
            settle_zero_amount_order(order)
            settle_zero_amount_order(order)

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertEqual(
            OrderStatusLog.objects.filter(
                order=order, old_status="pending", new_status="processing"
            ).count(),
            1,
        )
