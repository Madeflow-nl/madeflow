"""Tenant isolation tests for Customer."""

from __future__ import annotations

from django.test import TestCase

from core.test_mixins import TenantIsolationTestMixin
from customers.models import Customer
from products.models import PriceCategory


class CustomerTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that Customer queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.retail_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail A", slug="retail", is_active=True
        )
        self.retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail B", slug="retail", is_active=True
        )
        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a,
            name="Klant A",
            price_category=self.retail_a,
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b,
            name="Klant B",
            price_category=self.retail_b,
        )

    def test_for_tenant_returns_only_own_customers(self) -> None:
        """for_tenant() returns only customers belonging to the given tenant."""
        self.assert_tenant_isolated(Customer.objects, self.customer_a)

    def test_same_name_allowed_for_different_tenants(self) -> None:
        """Two tenants can have a customer with the same name."""
        duplicate = Customer.objects.create(
            tenant=self.tenant_b,
            name="Klant A",
            price_category=self.retail_b,
        )
        self.assertEqual(duplicate.name, "Klant A")
        self.assertEqual(duplicate.tenant, self.tenant_b)
