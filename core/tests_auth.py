"""
Auth requirement tests for all backoffice views.

These tests verify that all protected views require login.
If a decorator is accidentally removed, these tests will catch it.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation


class AuthRequiredTests(TestCase):
    """Test that all backoffice views require authentication."""

    tenant: Tenant
    customer: Customer
    location: PickupLocation
    order: Order

    @classmethod
    def setUpTestData(cls) -> None:
        """Create minimal fixtures for URL resolution."""
        cls.tenant = Tenant.objects.get(pk=1)

        # Minimal customer
        cls.customer = Customer.objects.create(
            tenant=cls.tenant,
            name="Test Customer",
            email="test@example.com",
        )

        # Minimal pickup location
        cls.location = PickupLocation.objects.create(
            name="Test Location",
            is_active=True,
            tenant=cls.tenant,
        )

        # Minimal order
        cls.order = Order.objects.create(
            tenant=cls.tenant,
            customer=cls.customer,
            pickup_location=cls.location,
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            total=Decimal("0.00"),
        )

    # =========================================================================
    # Core app
    # =========================================================================

    def test_home_requires_login(self) -> None:
        """core:home redirects to orders:list which requires login."""
        # core:home is a temporary redirect to /orders/
        resp = self.client.get(reverse("core:home"))
        self.assertEqual(resp.status_code, 302)
        # Following the redirect should require login (302 to login page)
        resp_final = self.client.get(reverse("orders:list"))
        self.assertEqual(resp_final.status_code, 302)

    def test_diagnostics_requires_login(self) -> None:
        """core:diagnostics requires login."""
        resp = self.client.get(reverse("core:diagnostics"))
        # diagnostics returns 404 for non-superuser, but 302 for anon
        self.assertIn(resp.status_code, (302, 404))

    # =========================================================================
    # Orders app
    # =========================================================================

    def test_order_list_requires_login(self) -> None:
        """orders:list requires login."""
        resp = self.client.get(reverse("orders:list"))
        self.assertEqual(resp.status_code, 302)

    def test_order_create_requires_login(self) -> None:
        """orders:create requires login."""
        resp = self.client.get(reverse("orders:create"))
        self.assertEqual(resp.status_code, 302)

    def test_order_list_api_requires_login(self) -> None:
        """orders:api_list requires login."""
        resp = self.client.get(reverse("orders:api_list"))
        self.assertEqual(resp.status_code, 302)

    def test_order_detail_requires_login(self) -> None:
        """orders:detail requires login."""
        resp = self.client.get(reverse("orders:detail", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_order_update_status_requires_login(self) -> None:
        """orders:update_status requires login."""
        resp = self.client.get(reverse("orders:update_status", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_order_bulk_update_status_requires_login(self) -> None:
        """orders:bulk_update_status requires login."""
        resp = self.client.get(reverse("orders:bulk_update_status"))
        self.assertEqual(resp.status_code, 302)

    def test_packing_slip_requires_login(self) -> None:
        """orders:packing_slip requires login."""
        resp = self.client.get(reverse("orders:packing_slip", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_batch_packing_slips_requires_login(self) -> None:
        """orders:batch_packing_slips requires login."""
        resp = self.client.get(reverse("orders:batch_packing_slips"))
        self.assertEqual(resp.status_code, 302)

    def test_print_preview_requires_login(self) -> None:
        """orders:print_preview requires login."""
        resp = self.client.get(reverse("orders:print_preview", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_api_update_lines_requires_login(self) -> None:
        """orders:api_update_lines requires login."""
        resp = self.client.get(reverse("orders:api_update_lines", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_api_add_line_requires_login(self) -> None:
        """orders:api_add_line requires login."""
        resp = self.client.get(reverse("orders:api_add_line", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_api_update_remarks_requires_login(self) -> None:
        """orders:api_update_remarks requires login."""
        resp = self.client.get(reverse("orders:api_update_remarks", args=[self.order.id]))
        self.assertEqual(resp.status_code, 302)

    def test_api_split_preview_requires_login(self) -> None:
        """orders:api_split_preview is een DRF-endpoint (IsAuthenticated): 403 voor anoniem."""
        resp = self.client.get(reverse("orders:api_split_preview", args=[self.order.id]))
        self.assertEqual(resp.status_code, 403)

    def test_api_split_execute_requires_login(self) -> None:
        """orders:api_split_execute is een DRF-endpoint (IsAuthenticated): 403 voor anoniem."""
        resp = self.client.get(reverse("orders:api_split_execute", args=[self.order.id]))
        self.assertEqual(resp.status_code, 403)

    # =========================================================================
    # Production app
    # =========================================================================

    # =========================================================================
    # Customers app
    # =========================================================================

    def test_customer_list_requires_login(self) -> None:
        """customers:list requires login."""
        resp = self.client.get(reverse("customers:list"))
        self.assertEqual(resp.status_code, 302)

    def test_customer_detail_requires_login(self) -> None:
        """customers:detail requires login."""
        resp = self.client.get(reverse("customers:detail", args=[self.customer.id]))
        self.assertEqual(resp.status_code, 302)

    def test_customer_statement_matrix_requires_login(self) -> None:
        """customers:export_statement_matrix requires login."""
        resp = self.client.get(
            reverse("customers:export_statement_matrix", args=[self.customer.id])
        )
        self.assertEqual(resp.status_code, 302)

    def test_customer_search_requires_login(self) -> None:
        """customers:customer_search requires login."""
        resp = self.client.get(reverse("customers:customer_search"))
        self.assertEqual(resp.status_code, 302)

    # =========================================================================
    # Global URLs (bakery_backoffice/urls.py)
    # =========================================================================

    def test_api_products_requires_login(self) -> None:
        """api_products requires login."""
        resp = self.client.get(reverse("api_products"))
        self.assertEqual(resp.status_code, 302)

    def test_admin_maintenance_tools_requires_login(self) -> None:
        """admin_maintenance_tools requires login."""
        resp = self.client.get(reverse("admin_maintenance_tools"))
        self.assertEqual(resp.status_code, 302)


class BackofficeLoginRedirectTest(TestCase):
    """Verify unauthenticated backoffice requests redirect to /login/."""

    def test_unauthenticated_backoffice_request_redirects_to_login(self) -> None:
        """A request to a protected backoffice URL should redirect to /login/."""
        response = self.client.get("/orders/dashboard/")
        self.assertEqual(response.status_code, 302)
        redirect_url: str = response["Location"]
        self.assertTrue(
            redirect_url.startswith("/login/"),
            f"Expected redirect to /login/, got {redirect_url}",
        )

    def test_redirect_includes_next_parameter(self) -> None:
        """The redirect should include the original URL as ?next= parameter."""
        response = self.client.get("/orders/dashboard/")
        redirect_url: str = response["Location"]
        self.assertIn("next=/orders/dashboard/", redirect_url)


class PermissionDeniedHandlerTests(TestCase):
    """Borgt dat role_required PermissionDenied raist en de backoffice-handler403
    de 403-pagina rendert (decoupling van de hardgecodeerde render in mixins.py).
    """

    def test_logged_in_without_staff_gets_backoffice_403(self) -> None:
        """Ingelogde user zonder TenantStaff op een rol-gated backoffice-URL
        krijgt 403 via handler403, met auth/403.html en de boodschap."""
        from django.contrib.auth.models import User

        User.objects.create_user(username="nostaff", password="nostaffpass")  # noqa: S106
        self.client.login(username="nostaff", password="nostaffpass")

        resp = self.client.get(reverse("orders:list"))

        self.assertEqual(resp.status_code, 403)
        self.assertTemplateUsed(resp, "auth/403.html")
        self.assertContains(resp, "Je hebt geen toegang", status_code=403)


class CsrfFailureBrandedPageTests(TestCase):
    """De CSRF-403 toont de branded pagina met menselijke taal, niet het kale
    Django-scherm (CSRF_FAILURE_VIEW -> bakery_backoffice.views.csrf_failure)."""

    def test_csrf_failure_renders_branded_page(self) -> None:
        from django.test import Client

        client = Client(enforce_csrf_checks=True)
        resp = client.post("/login/", {"username": "x", "password": "y"})

        self.assertEqual(resp.status_code, 403)
        self.assertTemplateUsed(resp, "auth/403_csrf.html")
        self.assertContains(resp, "Je sessie is verlopen", status_code=403)
        self.assertNotContains(resp, "CSRF verification failed", status_code=403)


class PublicViewsTests(TestCase):
    """Test that intentionally public views are accessible without login."""

    def test_healthz_is_public(self) -> None:
        """core:healthz is intentionally public (health check endpoint)."""
        resp = self.client.get(reverse("core:healthz"))
        self.assertEqual(resp.status_code, 200)

    def test_brandkit_css_is_public(self) -> None:
        """branding:brandkit_css is intentionally public (CSS endpoint)."""
        resp = self.client.get(reverse("branding:brandkit_css"))
        self.assertEqual(resp.status_code, 200)

    def test_login_page_is_public(self) -> None:
        """Login page is intentionally public."""
        resp = self.client.get(reverse("login"))
        self.assertEqual(resp.status_code, 200)

    def test_login_page_has_brandkit_context(self) -> None:
        """Login page includes BrandKit context for branding."""
        resp = self.client.get(reverse("login"))
        self.assertIn("brandkit_app_title", resp.context)


class BackofficeLogoutTests(TestCase):
    """Backoffice-logout wist de sessie en landt op het eigen inlogscherm.

    Regressie: de uitlogknop wees naar admin:logout, dat niet-superusers naar het
    admin-inlogscherm bounced zonder uit te loggen.
    """

    def test_logout_clears_session_and_redirects_to_login(self) -> None:
        user = User.objects.create_user(username="staffer", password="pw12345!")
        self.client.force_login(user)
        self.assertIn("_auth_user_id", self.client.session)

        resp = self.client.post(reverse("logout"))

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.headers["Location"], "/login/")
        self.assertNotIn("_auth_user_id", self.client.session)
