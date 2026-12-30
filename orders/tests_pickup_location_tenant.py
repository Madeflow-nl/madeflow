"""Tenant isolation tests for PickupLocation."""

from __future__ import annotations

from django.test import TestCase

from core.test_mixins import TenantIsolationTestMixin
from orders.models import PickupLocation


class PickupLocationTenantIsolationTest(TenantIsolationTestMixin, TestCase):
    """Verify that PickupLocation queries are scoped to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a,
            name="Winkel A",
            type="shop",
            is_active=True,
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b,
            name="Winkel B",
            type="shop",
            is_active=True,
        )

    def test_for_tenant_returns_only_own_locations(self) -> None:
        """for_tenant() returns only locations belonging to the given tenant."""
        self.assert_tenant_isolated(PickupLocation.objects, self.location_a)

    def test_same_name_allowed_for_different_tenants(self) -> None:
        """Two tenants can have a location with the same name."""
        duplicate = PickupLocation.objects.create(
            tenant=self.tenant_b,
            name="Winkel A",
            type="shop",
            is_active=True,
        )
        self.assertEqual(duplicate.name, "Winkel A")
        self.assertEqual(duplicate.tenant, self.tenant_b)
