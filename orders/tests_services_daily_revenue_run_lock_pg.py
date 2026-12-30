"""Twee runs van de dagomzet tegelijk voor dezelfde dag zonder locatie geven één rij."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from decimal import Decimal
from threading import Event
from typing import Any
from unittest import skipUnless

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import DailyRevenue, Order, OrderLine
from orders.services.daily_revenue import generate_daily_revenue
from products.models import PriceCategory, Product, VatCategory

DAG = date(2026, 5, 15)


@skipUnless(connection.vendor == "postgresql", "Het slot per bakkerij bestaat alleen op PostgreSQL")
class RevenueRunLockTests(FrozenTimeMixin, TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(name="Slotproef", slug="slotproef")
        category = PriceCategory.objects.create(tenant=self.tenant, slug="retail", name="Retail")
        customer = Customer.objects.create(
            tenant=self.tenant, name="Fictieve klant", price_category=category
        )
        vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )
        product = Product.objects.create(tenant=self.tenant, name="Proefbrood", vat_category=vat)
        moment = timezone.make_aware(datetime.combine(DAG, datetime.min.time()))
        for number in ("SLOT-1", "SLOT-2"):
            order = Order.objects.create(
                order_number=number,
                tenant=self.tenant,
                customer=customer,
                status="completed",
                order_date=moment,
                completed_at=moment,
                pickup_date=DAG,
                total=Decimal("7.63"),
                total_tax=Decimal("0.63"),
                payment_method="mollie",
            )
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("7.00"),
                total_price=Decimal("7.00"),
                total_tax=Decimal("0.63"),
                tax_rate=Decimal("0.0900"),
            )

    def test_tweede_run_wacht_en_maakt_geen_tweede_rij(self) -> None:
        first_has_lock, second_waiting = Event(), Event()

        def first_observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "pg_advisory_xact_lock" in sql:
                result = execute(sql, params, many, context)
                first_has_lock.set()
                return result
            if sql.startswith("INSERT") and '"orders_dailyrevenue"' in sql:
                # Pas schrijven als de tweede run bij het slot staat: zonder slot zou die nu
                # ook "nog geen rij" lezen en een tweede rij maken.
                self.assertTrue(second_waiting.wait(timeout=5))
            return execute(sql, params, many, context)

        def second_observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            if "pg_advisory_xact_lock" in sql:
                second_waiting.set()
            return execute(sql, params, many, context)

        def run(observe: Any) -> int:
            try:
                with connection.execute_wrapper(observe):
                    return len(generate_daily_revenue(self.tenant, DAG))
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(run, first_observe)
            # De tweede start pas als de eerste het slot heeft; anders is de volgorde toeval.
            self.assertTrue(first_has_lock.wait(timeout=5))
            second = workers.submit(run, second_observe)
            # De tweede vindt na het wachten geen losse bestellingen meer: de eerste nam ze mee.
            self.assertEqual((first.result(timeout=15), second.result(timeout=15)), (1, 0))

        rows = DailyRevenue.objects.filter(tenant=self.tenant, date=DAG)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().order_count, 2)
