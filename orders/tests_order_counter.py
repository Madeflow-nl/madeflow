"""Tests for OrderCounter atomic order number generation."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import transaction
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderCounter, PickupLocation
from products.models import PriceCategory


class OrderCounterTestBase(TestCase):
    """Shared setup for OrderCounter tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Test Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(self, **kwargs: Any) -> Order:
        """Create a minimal valid Order."""
        defaults = {
            "tenant": self.tenant,
            "customer": self.customer,
            "pickup_date": timezone.now().date(),
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


class OrderCounterNextNumberTest(OrderCounterTestBase):
    """Tests for OrderCounter.next_number()."""

    def test_next_number_increments(self) -> None:
        """Two calls to next_number return 1 and 2."""
        prefix = self.tenant.order_prefix or "ORD"
        year = timezone.now().year

        with transaction.atomic():
            n1 = OrderCounter.next_number(prefix, year)
        with transaction.atomic():
            n2 = OrderCounter.next_number(prefix, year)

        self.assertEqual(n1, 1)
        self.assertEqual(n2, 2)

    def test_different_prefixes_isolated(self) -> None:
        """Different prefixes have independent counters."""
        year = timezone.now().year

        with transaction.atomic():
            n_a = OrderCounter.next_number("AAA", year)
        with transaction.atomic():
            n_b = OrderCounter.next_number("BBB", year)

        self.assertEqual(n_a, 1)
        self.assertEqual(n_b, 1)

    def test_new_year_resets_counter(self) -> None:
        """Counter for a new year starts at 1."""
        prefix = self.tenant.order_prefix or "ORD"

        with transaction.atomic():
            OrderCounter.next_number(prefix, 2025)
            OrderCounter.next_number(prefix, 2025)

        with transaction.atomic():
            n = OrderCounter.next_number(prefix, 2026)

        self.assertEqual(n, 1)


class OrderNumberGenerationTest(OrderCounterTestBase):
    """Tests for _generate_order_number() using OrderCounter."""

    def test_format(self) -> None:
        """Order number matches format {prefix}-{year}-{seq:04d}."""
        order = self._create_order()
        prefix = self.tenant.order_prefix or "ORD"
        year = timezone.now().year

        assert order.order_number is not None
        self.assertTrue(
            order.order_number.startswith(f"{prefix}-{year}-"),
            f"Expected prefix {prefix}-{year}-, got {order.order_number}",
        )

    def test_two_orders_unique_numbers(self) -> None:
        """Two orders created in sequence get unique order numbers."""
        order1 = self._create_order()
        order2 = self._create_order()

        assert order1.order_number is not None
        assert order2.order_number is not None
        self.assertNotEqual(order1.order_number, order2.order_number)

        seq1 = int(order1.order_number.split("-")[-1])
        seq2 = int(order2.order_number.split("-")[-1])
        self.assertEqual(seq2, seq1 + 1)

    def test_uses_self_tenant(self) -> None:
        """_generate_order_number uses self.tenant prefix, not Tenant.load()."""
        tenant_b = Tenant.objects.create(
            name="Bakkerij B",
            slug="bakkerij-b2",
            order_prefix="ZZZ",
        )
        PriceCategory.objects.create(
            tenant=tenant_b,
            name="Retail",
            slug="retail",
        )
        customer_b = Customer.objects.create(
            tenant=tenant_b,
            name="Klant B",
            email="b@example.com",
        )
        order = self._create_order(tenant=tenant_b, customer=customer_b)

        assert order.order_number is not None
        self.assertTrue(
            order.order_number.startswith("ZZZ-"),
            f"Expected prefix ZZZ-, got {order.order_number}",
        )

    def test_shared_prefix_no_collision(self) -> None:
        """Two tenants with same prefix get unique order numbers."""
        tenant_b = Tenant.objects.create(
            name="Bakkerij B",
            slug="bakkerij-b3",
            order_prefix=self.tenant.order_prefix,
        )
        PriceCategory.objects.create(
            tenant=tenant_b,
            name="Retail",
            slug="retail",
        )
        customer_b = Customer.objects.create(
            tenant=tenant_b,
            name="Klant B",
            email="b2@example.com",
        )

        order_a = self._create_order()
        order_b = self._create_order(tenant=tenant_b, customer=customer_b)

        assert order_a.order_number is not None
        assert order_b.order_number is not None
        self.assertNotEqual(order_a.order_number, order_b.order_number)
