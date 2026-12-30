"""Tenant isolation tests for Product and ProductCategory."""

from __future__ import annotations

from django.test import TestCase

from core.test_mixins import TenantIsolationTestMixin
from products.models import Product, ProductCategory


class ProductTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that Product queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant_a,
            name="Volkoren",
            sku="VK-A",
        )
        self.product_b = Product.objects.create(
            tenant=self.tenant_b,
            name="Volkoren",
            sku="VK-B",
        )

    def test_for_tenant_returns_only_own_products(self) -> None:
        """for_tenant() returns only products belonging to the given tenant."""
        self.assert_tenant_isolated(Product.objects, self.product_a)

    def test_for_tenant_chains_with_active(self) -> None:
        """for_tenant() can be chained with active()."""
        qs = Product.objects.for_tenant(self.tenant_a).active()
        self.assertIn(self.product_a, qs)
        self.assertNotIn(self.product_b, qs)


class ProductCategoryTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that ProductCategory queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_a = ProductCategory.objects.create(
            tenant=self.tenant_a,
            name="Brood",
            slug="brood",
        )
        self.cat_b = ProductCategory.objects.create(
            tenant=self.tenant_b,
            name="Brood",
            slug="brood",
        )

    def test_for_tenant_returns_only_own_categories(self) -> None:
        """for_tenant() returns only categories belonging to the given tenant."""
        self.assert_tenant_isolated(ProductCategory.objects, self.cat_a)

    def test_same_slug_allowed_for_different_tenants(self) -> None:
        """Two tenants can have a category with the same slug."""
        self.assertEqual(self.cat_a.slug, "brood")
        self.assertEqual(self.cat_b.slug, "brood")
        self.assertNotEqual(self.cat_a.tenant, self.cat_b.tenant)
