"""Reusable test mixin for tenant isolation tests (commit 05-11)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth import get_user_model
from django.test import RequestFactory

from core.models import Tenant, TenantStaff

User = get_user_model()


class TenantIsolationTestMixin:
    """Mixin for Django TestCase that sets up two tenants and helpers.

    Provides:
    - ``self.tenant_a`` / ``self.tenant_b``: two distinct Tenant instances
    - ``self.user``: authenticated staff user
    - ``create_request(tenant)``: build a fake request with ``request.tenant`` set
    - ``assert_tenant_isolated(qs, obj_a)``: assert *obj_a* is NOT in the
      queryset scoped to ``tenant_b``

    Usage::

        class ProductIsolationTest(TenantIsolationTestMixin, TestCase):
            def setUp(self):
                super().setUp()
                # ... create test data ...

            def test_isolation(self):
                product = Product.objects.create(tenant=self.tenant_a, ...)
                self.assert_tenant_isolated(Product.objects, product)
    """

    tenant_a: Tenant
    tenant_b: Tenant
    user: Any

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        self.tenant_a = Tenant.objects.create(
            name="Bakkerij A",
            slug="bakkerij-a",
            domain="",
        )
        self.tenant_b = Tenant.objects.create(
            name="Bakkerij B",
            slug="bakkerij-b",
            domain="",
        )
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant_a, role=TenantStaff.ROLE_OWNER
        )
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant_b, role=TenantStaff.ROLE_OWNER
        )
        self._request_factory = RequestFactory()

    def create_request(
        self,
        tenant: Tenant,
        method: str = "GET",
        path: str = "/",
    ) -> Any:
        """Create a fake request with ``request.tenant`` set.

        Args:
            tenant: Tenant to attach to the request.
            method: HTTP method (default ``GET``).
            path: Request path (default ``/``).

        Returns:
            Request object with ``tenant`` and ``user`` attributes set.
        """
        factory_method = getattr(self._request_factory, method.lower())
        request = factory_method(path)
        request.tenant = tenant
        request.user = self.user
        return request

    def assert_tenant_isolated(
        self,
        manager: Any,
        obj_a: Any,
    ) -> None:
        """Assert that *obj_a* (belonging to tenant_a) is not visible via tenant_b.

        Verifies:
        1. ``manager.for_tenant(tenant_a)`` contains *obj_a*
        2. ``manager.for_tenant(tenant_b)`` does NOT contain *obj_a*

        Args:
            manager: A manager or queryset with ``for_tenant()`` method.
            obj_a: Object created under ``self.tenant_a``.
        """
        qs_a = manager.for_tenant(self.tenant_a)
        qs_b = manager.for_tenant(self.tenant_b)

        assert obj_a in qs_a, f"{obj_a!r} should be visible for tenant_a but is not"  # noqa: S101
        assert (
            obj_a not in qs_b
        ), f"{obj_a!r} should NOT be visible for tenant_b but is"  # noqa: S101
