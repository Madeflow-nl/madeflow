"""Tenant isolation tests for Order."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.test_mixins import TenantIsolationTestMixin
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory


class OrderTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that Order queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        retail_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail A", slug="retail", is_active=True
        )
        retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail B", slug="retail", is_active=True
        )
        customer_a = Customer.objects.create(
            tenant=self.tenant_a, name="Klant A", price_category=retail_a
        )
        customer_b = Customer.objects.create(
            tenant=self.tenant_b, name="Klant B", price_category=retail_b
        )
        location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )
        location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )
        self.order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=customer_a,
            pickup_date=date.today(),
            pickup_location=location_a,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        self.order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=customer_b,
            pickup_date=date.today(),
            pickup_location=location_b,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
        )

    def test_for_tenant_returns_only_own_orders(self) -> None:
        """for_tenant() returns only orders belonging to the given tenant."""
        self.assert_tenant_isolated(Order.objects, self.order_a)
