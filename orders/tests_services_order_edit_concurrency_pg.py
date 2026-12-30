"""Een regelbewerking mag een gelijktijdige verplaatsing niet klemzetten."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Event
from typing import Any
from unittest import skipUnless

from django.db import OperationalError, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import ActorType, Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_edit import OrderEditService, update_pickup_date
from products.models import DoughPool, DoughPoolMember, PriceCategory, Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleOrderLink, ScheduleTemplate


@skipUnless(connection.vendor == "postgresql", "Echte PostgreSQL-rijlocks vereist")
class OrderLineLockTests(FrozenTimeMixin, TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Regelproef", slug="regelproef", dough_pool_enabled=True
        )
        category = PriceCategory.objects.create(tenant=self.tenant, slug="retail", name="Retail")
        customer = Customer.objects.create(
            tenant=self.tenant, name="Fictieve klant", price_category=category
        )
        location = PickupLocation.objects.create(tenant=self.tenant, name="Proefwinkel")
        self.dough = DoughPool.objects.create(
            tenant=self.tenant,
            name="Regelcapaciteit",
            bake_schedule={
                str(i): {"bakes": True, "kilos": "10.000", "serves": [i]} for i in range(1, 8)
            },
        )
        self.product = Product.objects.create(tenant=self.tenant, name="Proefbrood")
        ProductPrice.objects.create(
            product=self.product, category=category, price=Decimal("1.00"), is_available=True
        )
        DoughPoolMember.objects.create(
            tenant=self.tenant,
            pool=self.dough,
            product=self.product,
            manual_dough_grams=Decimal("1000.00"),
        )
        self.order = Order.objects.create(
            order_number="LOCK-PROEF",
            tenant=self.tenant,
            customer=customer,
            order_date=timezone.now(),
            total=1,
            status="processing",
            payment_method="on_account",
            pickup_date=date(2026, 5, 15),
            pickup_location=location,
        )
        self.line = OrderLine.objects.create(
            order=self.order, product=self.product, quantity=1, unit_price=1, total_price=1
        )

    def _assert_move_and_line_edit_finish(self, kind: str) -> None:
        reached_lock, continue_edit = Event(), Event()

        def observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "FOR UPDATE" in sql and '"orders_order"' in sql and self.order.pk in params:
                reached_lock.set()
            result = execute(sql, params, many, context)
            if kind != "recurring" and "FOR UPDATE" in sql and '"products_doughpool"' in sql:
                reached_lock.set()
                if not continue_edit.wait(timeout=5):
                    raise AssertionError("De verplaatsingsproef gaf de regelbewerking niet vrij")
            return result

        def edit() -> dict[str, Any]:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                order = Order.objects.for_tenant(self.tenant).get(pk=self.order.pk)
                service = OrderEditService()
                with connection.execute_wrapper(observe):
                    if kind == "recurring":
                        from recurring_orders.services.levering_scope import _klaarstaande_mee

                        with transaction.atomic():
                            changed, unchanged = _klaarstaande_mee(
                                self.schedule,
                                date(2026, 5, 8),
                                None,
                                [{"product_id": self.product.pk, "quantity": 2}],
                                None,
                                ActorType.SYSTEM,
                            )
                        return {"success": len(changed) == 2 and not unchanged}
                    if kind == "customer":
                        return service.update_order_lines_for_customer(
                            order, [(self.product.pk, 2)]
                        )
                    if kind == "add":
                        return service.add_order_line(order, self.product.pk, 1)
                    return service.update_order_lines(
                        order,
                        [{"line_id": self.line.pk, "quantity": 2, "price": Decimal("1.00")}],
                    )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as workers:
            try:
                with transaction.atomic():
                    Order.objects.for_tenant(self.tenant).select_for_update().get(pk=self.order.pk)
                    future = workers.submit(edit)
                    self.assertTrue(reached_lock.wait(timeout=5))
                    try:
                        with transaction.atomic():
                            DoughPool.objects.for_tenant(self.tenant).select_for_update(
                                nowait=True
                            ).get(pk=self.dough.pk)
                    except OperationalError as exc:
                        self.fail(f"Regelbewerking houdt de deegpot vast vóór de order: {exc}")
                    self.assertTrue(
                        update_pickup_date(
                            self.order, date(2026, 5, 8), self.tenant, send_customer_mail=False
                        )
                    )
            finally:
                continue_edit.set()
            self.assertTrue(future.result(timeout=5)["success"])
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, date(2026, 5, 8))
        self.assertEqual(sum(self.order.lines.values_list("quantity", flat=True)), 2)

    def test_backoffice_regels_laten_de_verplaatsing_door(self) -> None:
        self._assert_move_and_line_edit_finish("backoffice")

    def test_klantregels_laten_de_verplaatsing_door(self) -> None:
        self._assert_move_and_line_edit_finish("customer")

    def test_toevoegen_laat_de_verplaatsing_door(self) -> None:
        self._assert_move_and_line_edit_finish("add")

    def test_reeks_vergrendelt_alle_orders_voor_de_eerste_regelbewerking(self) -> None:
        first = self.order
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=first.customer,
            pickup_location=first.pickup_location,
            payment_method="on_account",
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=first.customer,
            template=template,
            frequency="weekly",
            start_date=date(2026, 5, 8),
            next_run_date=date(2026, 5, 8),
        )
        self.order = Order.objects.create(
            order_number="LOCK-TWEEDE",
            tenant=self.tenant,
            customer=first.customer,
            pickup_location=first.pickup_location,
            pickup_date=date(2026, 5, 22),
            order_date=timezone.now(),
            status="processing",
            payment_method="on_account",
            total=1,
        )
        OrderLine.objects.create(
            order=self.order, product=self.product, quantity=1, unit_price=1, total_price=1
        )
        for order in (first, self.order):
            assert order.pickup_date is not None
            ScheduleOrderLink.objects.create(
                schedule=self.schedule, order=order, run_date=order.pickup_date
            )
        self._assert_move_and_line_edit_finish("recurring")
        self.assertEqual(sum(first.lines.values_list("quantity", flat=True)), 2)
