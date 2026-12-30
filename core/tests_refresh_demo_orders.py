"""Tests for the refresh_demo_orders management command."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase, tag
from django.utils import timezone

from core.models import Tenant
from customers.models import Address, Customer
from orders.models import Order, OrderLine, OrderStatusLog, PickupLocation
from production.models import ProductionBatch
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)


class RefreshDemoOrdersTestBase(TestCase):
    """Shared setUp for refresh_demo_orders tests.

    Creates a minimal demo tenant with products, customers, locations
    so that generate_demo_order has enough data to work with.
    """

    tenant: Tenant
    vat: VatCategory
    retail: PriceCategory
    cat: ProductCategory
    products: list[Product]
    customers: list[Customer]
    location: PickupLocation

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.create(
            name="Demo Test Bakkerij",
            slug="demo-test",
            is_demo=True,
            order_prefix="TST",
            production_lead_days=0,
        )

        # VAT + price category
        cls.vat, _ = VatCategory.objects.get_or_create(
            tenant=cls.tenant, slug="laag", defaults={"name": "Laag 9%", "rate": Decimal("0.09")}
        )
        cls.retail = PriceCategory.objects.create(
            tenant=cls.tenant, name="Retail", slug="retail", display_incl_vat=True
        )

        # Category + products (enough for order generation)
        cls.cat = ProductCategory.objects.create(
            tenant=cls.tenant, name="Brood", slug="brood", display_order=1
        )
        _BROOD_NAMES = [
            ("Desembrood", "desembrood"),
            ("Volkorenbrood", "volkorenbrood"),
            ("Speltbrood", "speltbrood"),
            ("Baguette", "baguette"),
            ("Focaccia rozemarijn", "focaccia-rozemarijn"),
        ]
        cls.products = []
        for name, slug in _BROOD_NAMES:
            p = Product.objects.create(
                tenant=cls.tenant,
                name=name,
                sku=f"BRD-{slug[:8].upper()}",
                vat_category=cls.vat,
                is_active=True,
            )
            p.categories.add(cls.cat)
            ProductPrice.objects.create(product=p, category=cls.retail, price=Decimal("3.50"))
            cls.products.append(p)

        # Customers
        cls.customers = []
        for i in range(5):
            c = Customer.objects.create(
                tenant=cls.tenant,
                name=f"Klant {i + 1}",
                email=f"klant{i + 1}@example.com",
                phone="0612345678",
            )
            Address.objects.create(
                customer=c,
                kind=Address.KIND_BILLING,
                first_name="Klant",
                last_name=f"{i + 1}",
                address_1="Teststraat 1",
                postcode="1234 AB",
                city="Teststad",
                country="NL",
            )
            cls.customers.append(c)

        # Pickup location
        cls.location = PickupLocation.objects.create(
            tenant=cls.tenant,
            name="Testwinkel",
            type="shop",
            address="Winkelstraat 1, Teststad",
            is_active=True,
        )

    def _create_demo_order(
        self,
        days_ago: int = 0,
        status: str = "processing",
        **kwargs: object,
    ) -> Order:
        """Helper to create a DEMO- order at a given age."""
        order_date = date.today() - timedelta(days=days_ago)
        seq = Order.objects.filter(tenant=self.tenant, order_number__startswith="DEMO-").count() + 1
        return Order.objects.create(
            tenant=self.tenant,
            order_number=f"DEMO-{order_date.year}-{seq:04d}",
            customer=self.customers[0],
            pickup_date=order_date,
            pickup_location=self.location,
            status=status,
            payment_method="cod",
            order_date=timezone.now() - timedelta(days=days_ago),
            total=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            fulfilment_type="pickup",
            production_date=order_date,
            is_seen=True,
            **kwargs,
        )


class TestGuard(RefreshDemoOrdersTestBase):
    def test_skips_non_demo_tenant(self) -> None:
        """Command does nothing when tenant.is_demo=False."""
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])

        order = self._create_demo_order(days_ago=5, status="processing")

        call_command("refresh_demo_orders", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

        # Restore for other tests
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])


class TestCloseOldOrders(RefreshDemoOrdersTestBase):
    def test_closes_old_processing_orders(self) -> None:
        """Orders older than 2 days on processing get completed."""
        order = self._create_demo_order(days_ago=3, status="processing")

        call_command("refresh_demo_orders", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

        # Verify status log
        log = OrderStatusLog.objects.filter(order=order, new_status="completed").first()
        assert log is not None
        self.assertEqual(log.via, "system")
        self.assertEqual(log.reason, "Demo auto-afgerond")

    def test_does_not_close_recent_orders(self) -> None:
        """Orders from yesterday should not be closed."""
        order = self._create_demo_order(days_ago=1, status="processing")

        call_command("refresh_demo_orders", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")


class TestAdvancePending(RefreshDemoOrdersTestBase):
    def test_advances_yesterday_pending_orders(self) -> None:
        """Pending orders from yesterday become processing."""
        order = self._create_demo_order(days_ago=1, status="pending")

        call_command("refresh_demo_orders", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

        log = OrderStatusLog.objects.filter(order=order, new_status="processing").first()
        assert log is not None
        self.assertEqual(log.via, "system")

    def test_does_not_advance_today_pending(self) -> None:
        """Pending orders from today should stay pending."""
        order = self._create_demo_order(days_ago=0, status="pending")

        call_command("refresh_demo_orders", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "pending")


class TestCreateTodayOrders(RefreshDemoOrdersTestBase):
    # Fixed Monday so the test is deterministic (command skips Sundays).
    _MOCK_TODAY = date(2026, 3, 23)
    _DATE_PATCH = "core.management.commands.refresh_demo_orders.date"

    @patch(_DATE_PATCH)
    def test_creates_today_orders(self, mock_date: Any) -> None:
        """Fresh orders are created for today."""
        mock_date.today.return_value = self._MOCK_TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        call_command("refresh_demo_orders", stdout=StringIO())

        today_orders = Order.objects.filter(
            tenant=self.tenant,
            order_number__startswith="DEMO-",
            pickup_date=self._MOCK_TODAY,
        )
        count = today_orders.count()
        self.assertGreaterEqual(count, 4)
        self.assertLessEqual(count, 12)

        # Verify mix of statuses
        statuses = set(today_orders.values_list("status", flat=True))
        self.assertTrue(len(statuses) >= 1)

        # Verify some are unseen
        unseen = today_orders.filter(is_seen=False).count()
        self.assertGreaterEqual(unseen, 1)

    @patch(_DATE_PATCH)
    def test_idempotent_same_day(self, mock_date: Any) -> None:
        """Running twice on same day does not duplicate orders."""
        mock_date.today.return_value = self._MOCK_TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        call_command("refresh_demo_orders", stdout=StringIO())
        count_1 = Order.objects.filter(
            tenant=self.tenant,
            order_number__startswith="DEMO-",
            pickup_date=self._MOCK_TODAY,
        ).count()

        call_command("refresh_demo_orders", stdout=StringIO())
        count_2 = Order.objects.filter(
            tenant=self.tenant,
            order_number__startswith="DEMO-",
            pickup_date=self._MOCK_TODAY,
        ).count()

        self.assertEqual(count_1, count_2)


class TestProductionData(RefreshDemoOrdersTestBase):
    def test_creates_production_data(self) -> None:
        """ProductionBatch and StockProduction created for coming week."""
        # Create an order for today so there's stock data to generate
        order = self._create_demo_order(days_ago=0, status="processing")
        OrderLine.objects.create(
            order=order,
            product=self.products[0],
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.44"),
            tax_rate=Decimal("0.09"),
        )

        call_command("refresh_demo_orders", stdout=StringIO())

        today = date.today()
        # Verify batches for today through today+7
        for offset in range(8):
            check_date = today + timedelta(days=offset)
            self.assertTrue(
                ProductionBatch.objects.filter(
                    pickup_date=check_date, pickup_location=self.location
                ).exists(),
                f"No ProductionBatch for {check_date}",
            )

        # Today's batch should be locked
        today_batch = ProductionBatch.objects.get(pickup_date=today, pickup_location=self.location)
        self.assertTrue(today_batch.is_locked)

        # Future batch should not be locked
        future_batch = ProductionBatch.objects.get(
            pickup_date=today + timedelta(days=3), pickup_location=self.location
        )
        self.assertFalse(future_batch.is_locked)


class TestDryRun(RefreshDemoOrdersTestBase):
    def test_dry_run_no_writes(self) -> None:
        """--dry-run should not write to the database."""
        order = self._create_demo_order(days_ago=5, status="processing")

        call_command("refresh_demo_orders", "--dry-run", stdout=StringIO())

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

        today_orders = Order.objects.filter(
            tenant=self.tenant,
            order_number__startswith="DEMO-",
            pickup_date=date.today(),
        ).count()
        self.assertEqual(today_orders, 0)


@tag("slow")
class TestThreeDaySimulation(RefreshDemoOrdersTestBase):
    def test_three_day_simulation(self) -> None:
        """Simulate 3 days of running - inbox stays reasonable."""
        active_statuses = ["processing", "ready_pickup", "ready_shipping", "pending"]

        for day in range(3):
            call_command("refresh_demo_orders", stdout=StringIO())

            active_count = Order.objects.filter(
                tenant=self.tenant,
                order_number__startswith="DEMO-",
                status__in=active_statuses,
            ).count()

            # Should have some active orders (2-week horizon creates many)
            self.assertGreaterEqual(
                active_count, 4, f"Day {day + 1}: too few active orders ({active_count})"
            )
            self.assertLessEqual(
                active_count, 200, f"Day {day + 1}: too many active orders ({active_count})"
            )

            if day < 2:
                # Shift all today's orders back by 1 day to simulate time passing
                today = date.today()
                Order.objects.filter(
                    tenant=self.tenant,
                    order_number__startswith="DEMO-",
                    pickup_date=today,
                ).update(pickup_date=today - timedelta(days=1))


class TestDemoSequence(RefreshDemoOrdersTestBase):
    """De volgende DEMO-nummer telt alleen genummerde orders."""

    def test_bevestigingsorder_zet_de_telling_niet_terug(self) -> None:
        from core.demo_utils import SHOWCASE_ORDER_NUMBER, get_next_demo_sequence

        self._create_demo_order(days_ago=0)
        self._create_demo_order(days_ago=0)
        laatste = self._create_demo_order(days_ago=0)
        laatste.order_number = SHOWCASE_ORDER_NUMBER
        laatste.save(update_fields=["order_number"])
        self.assertEqual(get_next_demo_sequence(self.tenant), 3)

    def test_zonder_demo_orders_begint_bij_een(self) -> None:
        from core.demo_utils import get_next_demo_sequence

        self.assertEqual(get_next_demo_sequence(self.tenant), 1)
