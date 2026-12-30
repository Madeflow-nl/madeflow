"""Tests for tenant-scoped manager, view mixin/decorator, and test mixin."""

from __future__ import annotations

from django.http import Http404
from django.test import RequestFactory, TestCase
from django.views import View

from alerts.models import Alert
from core.managers import TenantQuerySet
from core.mixins import TenantRequiredMixin, tenant_required
from core.models import Tenant
from core.test_mixins import TenantIsolationTestMixin

# ======================================================================
# TenantScopedManager / TenantQuerySet
# ======================================================================


class TenantQuerySetTests(TestCase):
    """Tests for TenantQuerySet.for_tenant()."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.objects.create(name="A", slug="a", domain="")
        self.tenant_b = Tenant.objects.create(name="B", slug="b", domain="")
        # Alert already has a tenant FK — use it as test model
        self.alert_a = Alert.objects.create(
            tenant=self.tenant_a,
            alert_type="test",
            title="Alert A",
            message="msg",
        )
        self.alert_b = Alert.objects.create(
            tenant=self.tenant_b,
            alert_type="test",
            title="Alert B",
            message="msg",
        )

    def test_for_tenant_filters_correctly(self) -> None:
        """for_tenant() returns only objects for the given tenant."""
        qs = Alert.objects.all()
        result = TenantQuerySet(model=Alert, using="default").for_tenant(self.tenant_a)
        self.assertIn(self.alert_a, result)
        self.assertNotIn(self.alert_b, result)

    def test_for_tenant_empty_for_wrong_tenant(self) -> None:
        """for_tenant() returns empty queryset when tenant has no objects."""
        tenant_c = Tenant.objects.create(name="C", slug="c", domain="")
        result = TenantQuerySet(model=Alert, using="default").for_tenant(tenant_c)
        self.assertEqual(result.count(), 0)


# ======================================================================
# TenantRequiredMixin (CBV)
# ======================================================================


class _TestView(TenantRequiredMixin, View):
    """Minimal view for testing TenantRequiredMixin."""

    def get(self, request: object) -> object:
        from django.http import HttpResponse

        return HttpResponse("ok")


class TenantRequiredMixinTests(TestCase):
    """Tests for TenantRequiredMixin."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="T", slug="t", domain="")

    def test_returns_404_when_tenant_is_none(self) -> None:
        """View returns 404 when request.tenant is None."""
        request = self.factory.get("/")
        request.tenant = None  # type: ignore[attr-defined]
        with self.assertRaises(Http404):
            _TestView.as_view()(request)

    def test_returns_404_when_tenant_missing(self) -> None:
        """View returns 404 when request has no tenant attribute."""
        request = self.factory.get("/")
        # Don't set tenant at all
        with self.assertRaises(Http404):
            _TestView.as_view()(request)

    def test_passes_with_valid_tenant(self) -> None:
        """View returns 200 when request.tenant is set."""
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = _TestView.as_view()(request)
        self.assertEqual(response.status_code, 200)


# ======================================================================
# tenant_required decorator (FBV)
# ======================================================================


class TenantRequiredDecoratorTests(TestCase):
    """Tests for @tenant_required decorator."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="T", slug="t-dec", domain="")

    def test_returns_404_when_tenant_is_none(self) -> None:
        """Decorated view raises 404 when request.tenant is None."""
        from django.http import HttpRequest, HttpResponse

        @tenant_required
        def my_view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        request = self.factory.get("/")
        request.tenant = None  # type: ignore[attr-defined]
        with self.assertRaises(Http404):
            my_view(request)

    def test_passes_with_valid_tenant(self) -> None:
        """Decorated view returns 200 when request.tenant is set."""
        from django.http import HttpRequest, HttpResponse

        @tenant_required
        def my_view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = my_view(request)
        self.assertEqual(response.status_code, 200)


# ======================================================================
# TenantIsolationTestMixin
# ======================================================================


class TenantIsolationTestMixinTests(TenantIsolationTestMixin, TestCase):
    """Tests for TenantIsolationTestMixin helpers."""

    def test_setup_creates_two_tenants(self) -> None:
        """setUp creates tenant_a and tenant_b."""
        self.assertIsNotNone(self.tenant_a)
        self.assertIsNotNone(self.tenant_b)
        self.assertNotEqual(self.tenant_a.pk, self.tenant_b.pk)

    def test_setup_creates_user(self) -> None:
        """setUp creates an authenticated staff user."""
        self.assertTrue(self.user.is_staff)

    def test_create_request_sets_tenant(self) -> None:
        """create_request() attaches tenant to request."""
        request = self.create_request(self.tenant_a)
        self.assertEqual(request.tenant, self.tenant_a)

    def test_create_request_sets_user(self) -> None:
        """create_request() attaches user to request."""
        request = self.create_request(self.tenant_a)
        self.assertEqual(request.user, self.user)

    def test_assert_tenant_isolated_passes(self) -> None:
        """assert_tenant_isolated passes when isolation is correct."""
        alert = Alert.objects.create(
            tenant=self.tenant_a,
            alert_type="test",
            title="Isolated",
            message="msg",
        )
        # Use TenantQuerySet directly since Alert.objects doesn't have for_tenant yet
        qs = TenantQuerySet(model=Alert, using="default")
        self.assert_tenant_isolated(qs, alert)

    def test_assert_tenant_isolated_fails_on_leak(self) -> None:
        """assert_tenant_isolated raises when object leaks to other tenant."""
        alert = Alert.objects.create(
            tenant=self.tenant_a,
            alert_type="test",
            title="Leaked",
            message="msg",
        )

        # Create a fake manager that doesn't filter — should fail
        class _LeakyManager:
            def for_tenant(self, tenant: object) -> object:
                return Alert.objects.all()

        with self.assertRaises(AssertionError):
            self.assert_tenant_isolated(_LeakyManager(), alert)
