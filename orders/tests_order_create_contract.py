"""Aanmaakcontract: opgeslagen snapshots, transactiegrenzen, nazorg en querybasis."""

from __future__ import annotations

import hashlib
from contextlib import nullcontext
from datetime import time, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine, OrderStatusLog, PickupLocation, PickupSlot
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_creation_flow import finalize_order_status
from orders.services.slot_capacity import check_slot_capacity
from payments.models import Payment
from products.models import Product, ProductPrice


class OrderCreateContractTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.day = timezone.localdate() + timedelta(days=7)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.products = []
        for index in range(10):
            product = Product.objects.create(
                tenant=self.tenant, name=f"Testbrood {index}", vat_category=self.vat_laag
            )
            ProductPrice.objects.create(
                product=product, category=self.price_category, price=Decimal("10.00")
            )
            self.products.append(product)

    def _create(self, *, count: int = 1, **kwargs: Any) -> tuple[Order, str]:
        values: dict[str, Any] = {
            "customer": self.customer,
            "tenant": self.tenant,
            "lines": [OrderLineInput(product_id=p.pk, quantity=1) for p in self.products[:count]],
            "fulfilment_type": "pickup",
            "payment_method": "mollie",
            "pickup_date": self.day,
            "pickup_location": self.location,
        }
        values.update(kwargs)
        return create_order(**values)

    def test_token_prices_and_tax_are_saved_without_creating_a_payment(self) -> None:
        order, token = self._create(notes="Zonder noten")
        order.refresh_from_db()
        self.assertEqual(str(order.tracking_token), token)
        self.assertEqual(order.tracking_token_hash, hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(Order.get_by_tracking_token(token, self.tenant), order)
        self.assertIsNone(Order.get_by_tracking_token(token, self.other_tenant))
        self.assertEqual(order.status, "pending")
        self.assertFalse(order.is_seen)
        self.assertEqual(order.total, Decimal("10.90"))
        self.assertEqual(order.total_tax, Decimal("0.90"))
        self.assertEqual(order.notes, "Zonder noten")
        line = order.lines.get()
        self.assertEqual(line.unit_price, Decimal("10.00"))
        self.assertEqual(line.unit_price_incl, Decimal("10.90"))
        self.assertEqual(line.tax_rate, Decimal("0.09"))
        self.assertEqual(line.total_price, Decimal("10.00"))
        self.assertEqual(line.total_tax, Decimal("0.90"))
        self.assertEqual(
            list(order.status_logs.values_list("old_status", "new_status", "via")),
            [("", "pending", "system")],
        )
        self.assertFalse(Payment.objects.exists())

    def _assert_phase_order(self, outer_atomic: bool) -> None:
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.day.isoweekday(),
            start_time=time(9),
            end_time=time(10),
        )
        lines = [
            OrderLineInput(product_id=self.products[0].pk, quantity=2),
            OrderLineInput(free_amount=Decimal("1.09"), vat_category_id=self.vat_laag.pk),
        ]
        events = []
        slot_checks = []

        def check_slot(*args: Any) -> None:
            slot_checks.append((len(connection.savepoint_ids), Order.objects.count()))
            check_slot_capacity(*args)

        def record(stage: str) -> None:
            saved = Order.objects.for_tenant(self.tenant).latest("pk")
            events.append((stage, len(connection.savepoint_ids), saved.lines.count(), saved.total))

        def finalize(order: Order, payment_method: str, **kwargs: Any) -> None:
            record("finalize")
            finalize_order_status(order, payment_method, **kwargs)

        with (
            patch(
                "orders.services.order_creation_flow.finalize_order_status", side_effect=finalize
            ),
            patch("orders.services.order_create.check_slot_capacity", side_effect=check_slot),
            patch(
                "orders.services.order_create.release_hold", side_effect=lambda *a: record("slot")
            ) as slot,
            patch(
                "orders.services.order_create.release_cart_dough",
                side_effect=lambda *a: record("dough"),
            ) as dough,
            patch(
                "orders.services.order_create.notify_if_day_full",
                side_effect=lambda *a: record("day"),
            ) as notify,
        ):
            with transaction.atomic() if outer_atomic else nullcontext():
                caller_depth = len(connection.savepoint_ids)
                order, _ = self._create(
                    lines=lines,
                    pickup_time_start=time(9),
                    session_key="test-session",
                    dough_holder="test-holder",
                    actor=self.user,
                )
                self.assertEqual(
                    [event[0] for event in events], ["finalize", "slot", "dough", "day"]
                )
                self.assertEqual(
                    [event[1] for event in events], [caller_depth + 1] + [caller_depth] * 3
                )
        self.assertEqual(slot_checks, [(caller_depth + 1, 0)])
        self.assertEqual([event[2] for event in events], [2] * 4)
        self.assertEqual([event[3] for event in events], [order.total] * 4)
        slot.assert_called_once_with(self.tenant, self.location, self.day, time(9), "test-session")
        dough.assert_called_once_with(
            self.tenant, self.day, "test-holder", [(self.products[0].pk, 2)]
        )
        notify.assert_called_once_with(self.tenant, self.location, self.day)

    def test_finalization_precedes_slot_dough_release_and_day_notification(self) -> None:
        self._assert_phase_order(outer_atomic=False)

    def test_aftercare_remains_inside_a_callers_outer_transaction(self) -> None:
        self._assert_phase_order(outer_atomic=True)

    def test_failure_after_lines_rolls_back_order_lines_token_and_status_log(self) -> None:
        before_failure = []

        def fail(order: Order, *args: Any) -> None:
            before_failure.append(
                (order.pk, order.lines.count(), order.total, bool(order.tracking_token_hash))
            )
            raise RuntimeError("test na regelopbouw")

        with (
            patch(
                "orders.services.order_create_persist._enforce_minimum_order_amount",
                side_effect=fail,
            ),
            patch("orders.services.order_creation_flow.finalize_order_status") as finalize,
            patch("orders.services.order_create._release_soft_holds") as release,
            patch("orders.services.order_create.notify_if_day_full") as notify,
        ):
            with self.assertRaisesMessage(RuntimeError, "test na regelopbouw"):
                self._create()
        self.assertEqual(len(before_failure), 1)
        self.assertEqual(before_failure[0][1:], (1, Decimal("10.90"), True))
        finalize.assert_not_called()
        release.assert_not_called()
        notify.assert_not_called()
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderLine.objects.exists())
        self.assertFalse(OrderStatusLog.objects.exists())
        self.assertFalse(Payment.objects.exists())

    def test_finalization_failure_also_prevents_aftercare(self) -> None:
        with (
            patch(
                "orders.services.order_creation_flow.finalize_order_status",
                side_effect=RuntimeError("test finalisatie"),
            ),
            patch("orders.services.order_create._release_soft_holds") as release,
            patch("orders.services.order_create.notify_if_day_full") as notify,
        ):
            with self.assertRaisesMessage(RuntimeError, "test finalisatie"):
                self._create()
        release.assert_not_called()
        notify.assert_not_called()
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderLine.objects.exists())
        self.assertFalse(OrderStatusLog.objects.exists())

    def test_query_baseline_with_one_and_ten_distinct_product_lines(self) -> None:
        measured = []
        for count in (1, 10):
            cache.clear()
            with CaptureQueriesContext(connection) as queries:
                order, _ = self._create(count=count)
            self.assertEqual(order.lines.count(), count)
            measured.append(len(queries))
        # Werkelijk gemeten vóór extractie op SQLite en PostgreSQL 16.
        # Geen vlak budget: bestaande queries voor elke afzonderlijke productregel.
        self.assertEqual(measured, [22, 82])
