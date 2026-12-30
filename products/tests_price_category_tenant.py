"""Tenant isolation tests for PriceCategory."""

from __future__ import annotations

from django.test import TestCase

from core.test_mixins import TenantIsolationTestMixin
from products.models import PriceCategory


class PriceCategoryTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that PriceCategory queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_a = PriceCategory.objects.create(
            tenant=self.tenant_a,
            name="Retail",
            slug="retail",
            is_active=True,
        )
        self.cat_b = PriceCategory.objects.create(
            tenant=self.tenant_b,
            name="Retail",
            slug="retail",
            is_active=True,
        )

    def test_for_tenant_returns_only_own_categories(self) -> None:
        """for_tenant() returns only categories belonging to the given tenant."""
        self.assert_tenant_isolated(PriceCategory.objects, self.cat_a)

    def test_same_slug_allowed_for_different_tenants(self) -> None:
        """Two tenants can have a category with the same slug."""
        self.assertEqual(self.cat_a.slug, "retail")
        self.assertEqual(self.cat_b.slug, "retail")
        self.assertNotEqual(self.cat_a.tenant, self.cat_b.tenant)
