"""Opslaghelpers laten finalisatie en de transactie bij de aanmaakcoördinator."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from orders.services.order_create import OrderLineInput
from orders.services.order_create_persist import create_order_header, populate_order_lines
from orders.services.order_create_prepare import PreparedOrderLines


class OrderCreatePersistTests(FrozenTimeMixin, TwoTenantTestCase):
    def _header(self) -> tuple[Order, str]:
        return create_order_header(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="counter",
            payment_method="mollie",
            pickup_date=timezone.localdate(),
            delivery_date=timezone.localdate(),
            pickup_location=None,
            pickup_time_start=None,
            notes="Bewaren",
            payment_term_days=14,
            idempotency_key="00000000-0000-0000-0000-000000000016",
            wants_invoice=True,
            created_via="",
            plan=None,
        )

    def test_header_keeps_pending_status_and_caller_saves_returned_token(self) -> None:
        order, token = self._header()
        self.assertIsNone(Order.get_by_tracking_token(token, self.tenant))
        order.save()
        self.assertEqual(Order.get_by_tracking_token(token, self.tenant), order)
        self.assertIsNone(Order.get_by_tracking_token(token, self.other_tenant))
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.delivery_date)
        self.assertEqual(order.production_date, timezone.localdate())
        self.assertTrue(order.is_seen)
        self.assertEqual(order.status_logs.get().new_status, "pending")
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertFalse(order.lines.exists())
        self.assertEqual(order.notes, "Bewaren")
        self.assertEqual(order.payment_term_days, 14)
        self.assertTrue(order.wants_invoice)

    def test_population_updates_totals_without_finalizing_and_rejects_foreign_order(self) -> None:
        order, _ = self._header()
        lines = [OrderLineInput(free_amount=Decimal("10.90"), vat_category_id=self.vat_laag.pk)]
        prepared = PreparedOrderLines(lines, {}, self.price_category, None)
        kwargs: dict[str, Any] = {
            "account": None,
            "actor": self.user,
            "gift": None,
            "shipping_product": None,
            "plan": None,
        }
        with self.assertNumQueries(0), self.assertRaisesMessage(ValueError, "deze tenant"):
            populate_order_lines(
                order,
                lines,
                prepared,
                tenant=self.other_tenant,
                fulfilment_type="counter",
                **kwargs,
            )
        populate_order_lines(
            order, lines, prepared, tenant=self.tenant, fulfilment_type="counter", **kwargs
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")
        self.assertEqual(order.status_logs.count(), 1)
        self.assertEqual(order.lines.count(), 1)
        self.assertEqual(order.total, Decimal("10.90"))
        self.assertEqual(order.total_tax, Decimal("0.90"))
