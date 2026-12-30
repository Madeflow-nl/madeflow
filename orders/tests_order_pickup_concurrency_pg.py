"""Orderverplaatsingen concurreren met checkout om dezelfde PostgreSQL-rijlock."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from decimal import Decimal
from threading import Event
from typing import Any

from django.db import OperationalError, connection, connections, transaction
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders import tests_slot_concurrency_pg as fixtures
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from orders.services.order_edit import update_pickup_date, update_pickup_location
from orders.services.slot_capacity import SlotFullError
from products.models import DoughPool, DoughPoolMember, Product


class PickupEditConcurrencyTests(FrozenTimeMixin, fixtures.SlotConcurrencyPostgresTests):
    # TransactionTestCase uit de fixture: workers moeten echte commits kunnen zien.
    def _move(self, kind: str, order_id: int) -> str:
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '200ms'")
                order = Order.objects.for_tenant(self.tenant).get(pk=order_id)
                if kind == "date":
                    update_pickup_date(order, self.day, self.tenant, send_customer_mail=False)
                else:
                    update_pickup_location(order, self.location, self.tenant)
            return "toegelaten"
        except OperationalError as exc:
            if "lock timeout" not in str(exc):
                raise
            return "wacht op rijlock"
        except SlotFullError:
            return "vol"
        finally:
            connections.close_all()

    def test_date_and_location_wait_for_checkout_and_then_refuse_full_slot(self) -> None:
        other = PickupLocation.objects.create(tenant=self.tenant, name="Andere winkel")
        for kind in ("date", "location"):
            with self.subTest(kind=kind):
                order = Order.objects.create(
                    order_number=f"F11-{kind}",
                    tenant=self.tenant,
                    customer=self.customer,
                    order_date=timezone.now(),
                    total=0,
                    status="processing",
                    pickup_time_start=time(10),
                    pickup_date=date(2026, 5, 15) if kind == "date" else self.day,
                    pickup_location=self.location if kind == "date" else other,
                )
                original = (order.pickup_date, order.pickup_location_id)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        self._check()
                        self.assertEqual(
                            pool.submit(self._move, kind, order.pk).result(timeout=5),
                            "wacht op rijlock",
                        )
                        blocker = Order.objects.create(
                            tenant=self.tenant,
                            customer=self.customer,
                            order_date=timezone.now(),
                            total=0,
                            pickup_date=self.day,
                            pickup_location=self.location,
                            pickup_time_start=time(10),
                        )
                    self.assertEqual(
                        pool.submit(self._move, kind, order.pk).result(timeout=5), "vol"
                    )
                order.refresh_from_db()
                self.assertEqual((order.pickup_date, order.pickup_location_id), original)
                blocker.delete()

    def test_dough_pool_lock_precedes_slot_lock_like_checkout(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        dough = DoughPool.objects.create(
            tenant=self.tenant,
            name="Slotvolgorde",
            bake_schedule={
                str(i): {"bakes": True, "kilos": "10.000", "serves": [i]} for i in range(1, 8)
            },
        )
        product = Product.objects.create(tenant=self.tenant, name="Proefbrood")
        DoughPoolMember.objects.create(
            tenant=self.tenant, pool=dough, product=product, manual_dough_grams=Decimal("1000.00")
        )
        order = Order.objects.create(
            order_number="F11-lockvolgorde",
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=0,
            status="processing",
            pickup_time_start=time(10),
            pickup_date=date(2026, 5, 15),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )
        reached_pool = Event()

        def observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "FOR UPDATE" in sql and '"products_doughpool"' in sql:
                reached_pool.set()
            return execute(sql, params, many, context)

        def move() -> bool:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                with connection.execute_wrapper(observe):
                    return update_pickup_date(
                        order, self.day, self.tenant, send_customer_mail=False
                    )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            with transaction.atomic():
                DoughPool.objects.for_tenant(self.tenant).select_for_update().get(pk=dough.pk)
                future = workers.submit(move)
                self.assertTrue(reached_pool.wait(timeout=5))
                # De worker wacht op deegcapaciteit en mag het tijdslot nog niet vasthouden.
                PickupSlot.objects.for_tenant(self.tenant).select_for_update(nowait=True).get(
                    location=self.location, weekday=self.day.isoweekday(), start_time=time(10)
                )
            self.assertTrue(future.result(timeout=5))
