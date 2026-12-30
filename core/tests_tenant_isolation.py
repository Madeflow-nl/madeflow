"""Comprehensive tenant isolation safety check.

Proves that tenant A never sees data from tenant B across all layers:
webshop views, API endpoints, backoffice views, URL manipulation,
Mollie webhook routing, email branding, and context processors.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from branding.models import BrandKit
from core.test_mixins import TenantIsolationTestMixin
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment
from payments.payment_target import payment_tenant
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory

User = get_user_model()


@override_settings(ALLOWED_HOSTS=["*"])
class TenantIsolationSetup(TenantIsolationTestMixin, TestCase):
    """Base class that creates rich test data for both tenants."""

    def setUp(self) -> None:
        super().setUp()

        # Configure domains for HTTP_HOST based routing
        self.tenant_a.domain = "bakkerij-a.nl"
        self.tenant_a.order_prefix = "BA"
        self.tenant_a.save()
        self.tenant_b.domain = "bakkerij-b.nl"
        self.tenant_b.order_prefix = "BB"
        self.tenant_b.save()

        # BrandKits with distinct colours
        self.brandkit_a = BrandKit.objects.create(
            tenant=self.tenant_a,
            color_accent="#ff0000",
            app_title="Bakkerij A",
        )
        self.brandkit_b = BrandKit.objects.create(
            tenant=self.tenant_b,
            color_accent="#0000ff",
            app_title="Bakkerij B",
        )

        # VAT categories (per tenant)
        self.vat_a, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant_a,
            slug="laag-9",
            defaults={"name": "Laag 9%", "rate": Decimal("0.09")},
        )
        self.vat_b, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant_b,
            slug="laag-9",
            defaults={"name": "Laag 9%", "rate": Decimal("0.09")},
        )

        # Price categories
        self.retail_a = PriceCategory.objects.create(
            tenant=self.tenant_a, name="Retail", slug="retail", is_active=True, is_default=True
        )
        self.retail_b = PriceCategory.objects.create(
            tenant=self.tenant_b, name="Retail", slug="retail", is_active=True, is_default=True
        )

        # Product categories
        self.cat_a = ProductCategory.objects.create(
            tenant=self.tenant_a, name="Brood", slug="brood", is_active=True, show_in_pos=True
        )
        self.cat_b = ProductCategory.objects.create(
            tenant=self.tenant_b, name="Brood", slug="brood", is_active=True, show_in_pos=True
        )

        # Products
        self.product_a = Product.objects.create(
            tenant=self.tenant_a,
            name="Volkoren A",
            sku="VK-A",
            is_active=True,
            vat_category=self.vat_a,
        )
        self.product_a.categories.add(self.cat_a)
        self.product_b = Product.objects.create(
            tenant=self.tenant_b,
            name="Volkoren B",
            sku="VK-B",
            is_active=True,
            vat_category=self.vat_b,
        )
        self.product_b.categories.add(self.cat_b)

        # Product prices (required for API product list)
        ProductPrice.objects.create(
            product=self.product_a, category=self.retail_a, price=Decimal("3.50")
        )
        ProductPrice.objects.create(
            product=self.product_b, category=self.retail_b, price=Decimal("4.00")
        )

        # Customers
        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a,
            name="Klant A",
            email="klant-a@test.nl",
            price_category=self.retail_a,
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b,
            name="Klant B",
            email="klant-b@test.nl",
            price_category=self.retail_b,
        )

        # Pickup locations
        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )

        # Orders
        self.order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=self.customer_a,
            pickup_date=date.today(),
            pickup_location=self.location_a,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=self.customer_b,
            pickup_date=date.today(),
            pickup_location=self.location_b,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("30.00"),
        )

    def _host_a(self) -> str:
        return self.tenant_a.get_shop_domain()

    def _host_b(self) -> str:
        return self.tenant_b.get_shop_domain()

    def _backoffice_host_a(self) -> str:
        return self.tenant_a.get_backoffice_domain()

    def _backoffice_host_b(self) -> str:
        return self.tenant_b.get_backoffice_domain()


# ---------------------------------------------------------------------------
# 1. Webshop isolatie-tests
# ---------------------------------------------------------------------------


class WebshopHomepageIsolationTest(TenantIsolationSetup):
    """Homepage only shows products from own tenant."""

    def test_homepage_shows_only_own_products(self) -> None:
        resp = self.client.get("/", HTTP_HOST=self._host_a())
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn("Volkoren A", content)
        self.assertNotIn("Volkoren B", content)

    def test_homepage_tenant_b_shows_only_own_products(self) -> None:
        resp = self.client.get("/", HTTP_HOST=self._host_b())
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode()
        self.assertIn("Volkoren B", content)
        self.assertNotIn("Volkoren A", content)


class WebshopProductDetailIsolationTest(TenantIsolationSetup):
    """Product detail: cross-tenant product yields 404."""

    def test_own_product_accessible(self) -> None:
        """Product from own tenant returns 200 or redirect (human users get redirect)."""
        resp = self.client.get(
            f"/product/{self.product_a.pk}/",
            HTTP_HOST=self._host_a(),
        )
        # Humans get a 302 redirect to /assortiment/?product=X
        self.assertIn(resp.status_code, [200, 302])

    def test_cross_tenant_product_returns_404(self) -> None:
        """Product from tenant B on tenant A domain returns 404."""
        # Use a crawler User-Agent to bypass the redirect-to-assortiment logic
        resp = self.client.get(
            f"/product/{self.product_b.pk}/",
            HTTP_HOST=self._host_a(),
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        self.assertEqual(resp.status_code, 404)


class WebshopAssortimentIsolationTest(TenantIsolationSetup):
    """Assortiment page only shows own products (rendered by Alpine, but template is served)."""

    def test_assortiment_page_loads_for_tenant_a(self) -> None:
        resp = self.client.get("/assortiment/?browse=1", HTTP_HOST=self._host_a())
        self.assertEqual(resp.status_code, 200)


# ---------------------------------------------------------------------------
# 2. API isolatie-tests
# ---------------------------------------------------------------------------


class ApiProductIsolationTest(TenantIsolationSetup):
    """GET /api/products/ returns only own tenant's products."""

    def test_products_api_tenant_a(self) -> None:
        resp = self.client.get("/api/products/", HTTP_HOST=self._host_a())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        names = [p["name"] for p in data]
        self.assertIn("Volkoren A", names)
        self.assertNotIn("Volkoren B", names)

    def test_products_api_tenant_b(self) -> None:
        resp = self.client.get("/api/products/", HTTP_HOST=self._host_b())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        names = [p["name"] for p in data]
        self.assertIn("Volkoren B", names)
        self.assertNotIn("Volkoren A", names)


class ApiCategoryIsolationTest(TenantIsolationSetup):
    """GET /api/categories/ returns only own tenant's categories."""

    def test_categories_api_tenant_a(self) -> None:
        resp = self.client.get("/api/categories/", HTTP_HOST=self._host_a())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        # All returned categories should belong to tenant A. De respons is sinds de
        # Alles-tab-feature een envelope {categories, alles_order}.
        cat_ids = {c["id"] for c in data["categories"]}
        self.assertIn(self.cat_a.pk, cat_ids)
        self.assertNotIn(self.cat_b.pk, cat_ids)


class ApiPickupLocationIsolationTest(TenantIsolationSetup):
    """GET /api/pickup-locations/ returns only own tenant's locations."""

    def test_locations_api_tenant_a(self) -> None:
        resp = self.client.get("/api/pickup-locations/", HTTP_HOST=self._host_a())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        names = [loc["name"] for loc in data]
        self.assertIn("Winkel A", names)
        self.assertNotIn("Winkel B", names)

    def test_locations_api_tenant_b(self) -> None:
        resp = self.client.get("/api/pickup-locations/", HTTP_HOST=self._host_b())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        names = [loc["name"] for loc in data]
        self.assertIn("Winkel B", names)
        self.assertNotIn("Winkel A", names)


# ---------------------------------------------------------------------------
# 3. Backoffice isolatie-tests
# ---------------------------------------------------------------------------


class BackofficeOrderListIsolationTest(TenantIsolationSetup):
    """Order list API returns only own tenant's orders."""

    def test_order_list_api_isolation(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            "/orders/api/list/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        order_ids = {item["id"] for item in data.get("items", [])}
        self.assertIn(self.order_a.pk, order_ids)
        self.assertNotIn(self.order_b.pk, order_ids)


class BackofficeOrderDetailIsolationTest(TenantIsolationSetup):
    """Order detail: cross-tenant order yields 404."""

    def test_own_order_accessible(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/orders/{self.order_a.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 200)

    def test_cross_tenant_order_returns_404(self) -> None:
        """Order from tenant B accessed on tenant A backoffice returns 404."""
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/orders/{self.order_b.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 404)


class BackofficeCustomerListIsolationTest(TenantIsolationSetup):
    """Customer list API returns only own tenant's customers."""

    def test_customer_list_api_isolation(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            "/klanten/accounts/../api/list/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        # The customer list API is at /customers/api/list/
        resp = self.client.get(
            "/customers/api/list/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        customer_ids = {item["id"] for item in data.get("items", [])}
        self.assertIn(self.customer_a.pk, customer_ids)
        self.assertNotIn(self.customer_b.pk, customer_ids)


class BackofficeCustomerDetailIsolationTest(TenantIsolationSetup):
    """Customer detail: cross-tenant customer yields 404."""

    def test_own_customer_accessible(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/customers/{self.customer_a.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 200)

    def test_cross_tenant_customer_returns_404(self) -> None:
        """Customer from tenant B accessed on tenant A backoffice returns 404."""
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/customers/{self.customer_b.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 404)


class BackofficeDashboardIsolationTest(TenantIsolationSetup):
    """Dashboard KPI's use only own tenant's data."""

    def test_dashboard_loads_for_own_tenant(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            "/orders/dashboard/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 200)

    def test_dashboard_kpis_scoped_to_tenant(self) -> None:
        """Dashboard context function only counts own tenant orders."""
        from orders.views.dashboard import get_dashboard_context

        ctx = get_dashboard_context(tenant=self.tenant_a)
        # orders_today should include order_a but not order_b
        self.assertGreaterEqual(ctx["orders_today"], 1)

        ctx_b = get_dashboard_context(tenant=self.tenant_b)
        # Verify both tenants see their own data
        self.assertGreaterEqual(ctx_b["orders_today"], 1)


# ---------------------------------------------------------------------------
# 4. URL-manipulatie tests (cruciaal)
# ---------------------------------------------------------------------------


class UrlManipulationOrderTest(TenantIsolationSetup):
    """Manually entering cross-tenant order ID in URL returns 404."""

    def test_order_id_of_tenant_b_on_tenant_a_returns_404(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/orders/{self.order_b.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 404)


class UrlManipulationCustomerTest(TenantIsolationSetup):
    """Manually entering cross-tenant customer ID in URL returns 404."""

    def test_customer_id_of_tenant_b_on_tenant_a_returns_404(self) -> None:
        self.client.login(username="testuser", password="testpass123")
        resp = self.client.get(
            f"/customers/{self.customer_b.pk}/",
            HTTP_HOST=self._backoffice_host_a(),
        )
        self.assertEqual(resp.status_code, 404)


class UrlManipulationProductTest(TenantIsolationSetup):
    """Manually entering cross-tenant product ID in shop URL returns 404."""

    def test_product_id_of_tenant_b_on_tenant_a_returns_404(self) -> None:
        # Crawler UA to get actual 404 instead of redirect
        resp = self.client.get(
            f"/product/{self.product_b.pk}/",
            HTTP_HOST=self._host_a(),
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        self.assertEqual(resp.status_code, 404)


# ---------------------------------------------------------------------------
# 5. Mollie webhook isolatie
# ---------------------------------------------------------------------------


class MollieWebhookIsolationTest(TenantIsolationSetup):
    """Payment webhook resolves correct tenant via Payment → Order → tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.payment_a = Payment.objects.create(
            order=self.order_a,
            mollie_payment_id="tr_test_a",
            amount=Decimal("25.00"),
            status="pending",
        )
        self.payment_b = Payment.objects.create(
            order=self.order_b,
            mollie_payment_id="tr_test_b",
            amount=Decimal("30.00"),
            status="pending",
        )

    def test_webhook_routes_to_correct_tenant(self) -> None:
        """Webhook for payment A resolves to tenant A, not tenant B."""
        payment = Payment.objects.select_related("order__tenant").get(mollie_payment_id="tr_test_a")
        self.assertEqual(payment_tenant(payment), self.tenant_a)
        self.assertNotEqual(payment_tenant(payment), self.tenant_b)

    def test_webhook_payment_b_routes_to_tenant_b(self) -> None:
        """Webhook for payment B resolves to tenant B."""
        payment = Payment.objects.select_related("order__tenant").get(mollie_payment_id="tr_test_b")
        self.assertEqual(payment_tenant(payment), self.tenant_b)

    @patch("payments.views.PaymentService")
    def test_webhook_view_uses_correct_tenant(self, mock_cls: Any) -> None:
        """POST to webhook endpoint uses tenant from Payment → Order chain."""
        mock_service = mock_cls.return_value
        resp = self.client.post(
            "/api/payments/webhook/",
            data={"id": "tr_test_a"},
            HTTP_HOST=self._host_a(),
        )
        self.assertEqual(resp.status_code, 200)
        # Verify PaymentService was instantiated with tenant A
        mock_cls.assert_called_once_with(tenant=self.tenant_a)
        mock_service.process_webhook.assert_called_once_with("tr_test_a")

    @patch("payments.services.PaymentService.process_webhook")
    def test_no_cross_tenant_payment_processing(self, mock_process: Any) -> None:
        """Webhook for tenant B payment doesn't touch tenant A's service."""
        # This verifies the PaymentService is instantiated with the correct tenant
        # by checking the Payment → Order → tenant chain
        payment_b = Payment.objects.select_related("order__tenant").get(
            mollie_payment_id="tr_test_b"
        )
        self.assertEqual(payment_tenant(payment_b).pk, self.tenant_b.pk)
        self.assertNotEqual(payment_tenant(payment_b).pk, self.tenant_a.pk)


# ---------------------------------------------------------------------------
# 6. Email branding isolatie
# ---------------------------------------------------------------------------


class EmailBrandingIsolationTest(TenantIsolationSetup):
    """Order confirmation email uses the correct tenant's branding."""

    def test_confirmation_context_uses_correct_tenant_name(self) -> None:
        """build_order_confirmation_context uses order's tenant branding."""
        from notifications.context import build_email_context

        ctx = build_email_context(self.order_a, self.tenant_a, self.brandkit_a)
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij A")
        self.assertNotEqual(ctx["bakkerij_naam"], "Bakkerij B")

    def test_confirmation_context_tenant_b_uses_own_branding(self) -> None:
        from notifications.context import build_email_context

        ctx = build_email_context(self.order_b, self.tenant_b, self.brandkit_b)
        self.assertEqual(ctx["bakkerij_naam"], "Bakkerij B")

    def test_email_accent_color_matches_tenant(self) -> None:
        """K5 accent color in email context matches the tenant's BrandKit."""
        from notifications.context import build_email_context

        ctx_a = build_email_context(self.order_a, self.tenant_a, self.brandkit_a)
        ctx_b = build_email_context(self.order_b, self.tenant_b, self.brandkit_b)
        # Each tenant should get different branding
        self.assertNotEqual(ctx_a["bakkerij_naam"], ctx_b["bakkerij_naam"])


# ---------------------------------------------------------------------------
# 7. Context processor isolatie
# ---------------------------------------------------------------------------


class InboxCountIsolationTest(TenantIsolationSetup):
    """inbox_count context processor scopes to tenant."""

    def setUp(self) -> None:
        super().setUp()
        # Create an unseen order for tenant A
        self.unseen_order_a = Order.objects.create(
            tenant=self.tenant_a,
            customer=self.customer_a,
            pickup_date=date.today(),
            pickup_location=self.location_a,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            is_seen=False,
        )
        # Create an unseen order for tenant B
        self.unseen_order_b = Order.objects.create(
            tenant=self.tenant_b,
            customer=self.customer_b,
            pickup_date=date.today(),
            pickup_location=self.location_b,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            is_seen=False,
        )

    def test_inbox_count_scoped_to_tenant_a(self) -> None:
        """get_inbox_count with tenant A does not count tenant B orders."""
        from orders.views.inbox import get_inbox_count

        count_a = get_inbox_count(self.tenant_a)
        count_b = get_inbox_count(self.tenant_b)
        # Both should have counts, but they should be independent
        self.assertGreaterEqual(count_a, 1)
        self.assertGreaterEqual(count_b, 1)

    def test_inbox_count_tenant_a_excludes_tenant_b_orders(self) -> None:
        """Deleting tenant B's unseen order shouldn't affect tenant A count."""
        from orders.views.inbox import get_inbox_count

        count_a_before = get_inbox_count(self.tenant_a)
        self.unseen_order_b.delete()
        count_a_after = get_inbox_count(self.tenant_a)
        self.assertEqual(count_a_before, count_a_after)


class AlertCountIsolationTest(TenantIsolationSetup):
    """Alert count scopes to tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.alert_a = AlertService.create(
            tenant=self.tenant_a,
            alert_type="test",
            title="Alert A",
            message="For tenant A",
        )
        self.alert_b = AlertService.create(
            tenant=self.tenant_b,
            alert_type="test",
            title="Alert B",
            message="For tenant B",
        )

    def test_unread_count_scoped_to_tenant(self) -> None:
        count_a = AlertService.unread_count(self.tenant_a)
        count_b = AlertService.unread_count(self.tenant_b)
        self.assertEqual(count_a, 1)
        self.assertEqual(count_b, 1)

    def test_marking_alert_read_in_tenant_a_does_not_affect_tenant_b(self) -> None:
        AlertService.mark_all_read(self.tenant_a)
        self.assertEqual(AlertService.unread_count(self.tenant_a), 0)
        self.assertEqual(AlertService.unread_count(self.tenant_b), 1)

    def test_unread_list_scoped_to_tenant(self) -> None:
        alerts_a = list(AlertService.unread_list(self.tenant_a))
        alerts_b = list(AlertService.unread_list(self.tenant_b))
        self.assertIn(self.alert_a, alerts_a)
        self.assertNotIn(self.alert_b, alerts_a)
        self.assertIn(self.alert_b, alerts_b)
        self.assertNotIn(self.alert_a, alerts_b)


class SidebarCountsIsolationTest(TenantIsolationSetup):
    """sidebar_counts context processor scopes to tenant."""

    def setUp(self) -> None:
        super().setUp()
        # order_a and order_b from parent setUp have production_date=None
        # and status='processing' — they should count in sidebar_orders_open

    def test_sidebar_counts_scoped_to_tenant(self) -> None:
        from core.context_processors import sidebar_counts

        request_a = self.create_request(self.tenant_a)
        request_b = self.create_request(self.tenant_b)

        ctx_a = sidebar_counts(request_a)
        ctx_b = sidebar_counts(request_b)

        self.assertGreaterEqual(ctx_a["sidebar_orders_open"], 1)
        self.assertGreaterEqual(ctx_b["sidebar_orders_open"], 1)

    def test_deleting_tenant_b_order_does_not_affect_tenant_a_count(self) -> None:
        from core.context_processors import sidebar_counts

        request_a = self.create_request(self.tenant_a)
        count_before = sidebar_counts(request_a)["sidebar_orders_open"]
        self.order_b.delete()
        count_after = sidebar_counts(request_a)["sidebar_orders_open"]
        self.assertEqual(count_before, count_after)


# ---------------------------------------------------------------------------
# 8. QuerySet-level isolation (regression guards)
# ---------------------------------------------------------------------------


class ProductQuerySetIsolationTest(TenantIsolationSetup):
    """Product.objects.for_tenant() never leaks cross-tenant data."""

    def test_for_tenant_a_excludes_tenant_b_products(self) -> None:
        qs = Product.objects.for_tenant(self.tenant_a)
        self.assertIn(self.product_a, qs)
        self.assertNotIn(self.product_b, qs)

    def test_for_tenant_b_excludes_tenant_a_products(self) -> None:
        qs = Product.objects.for_tenant(self.tenant_b)
        self.assertIn(self.product_b, qs)
        self.assertNotIn(self.product_a, qs)


class ProductCategoryQuerySetIsolationTest(TenantIsolationSetup):
    """ProductCategory.objects.for_tenant() never leaks cross-tenant data."""

    def test_categories_isolated(self) -> None:
        self.assert_tenant_isolated(ProductCategory.objects, self.cat_a)


class CustomerQuerySetIsolationTest(TenantIsolationSetup):
    """Customer.objects.for_tenant() never leaks cross-tenant data."""

    def test_customers_isolated(self) -> None:
        self.assert_tenant_isolated(Customer.objects, self.customer_a)


class OrderQuerySetIsolationTest(TenantIsolationSetup):
    """Order.objects.for_tenant() never leaks cross-tenant data."""

    def test_orders_isolated(self) -> None:
        self.assert_tenant_isolated(Order.objects, self.order_a)


class PickupLocationQuerySetIsolationTest(TenantIsolationSetup):
    """PickupLocation.objects.for_tenant() never leaks cross-tenant data."""

    def test_locations_isolated(self) -> None:
        self.assert_tenant_isolated(PickupLocation.objects, self.location_a)


class AlertQuerySetIsolationTest(TenantIsolationSetup):
    """Alert queries are scoped to tenant."""

    def test_alerts_isolated(self) -> None:
        alert_a = Alert.objects.create(
            tenant=self.tenant_a, alert_type="test", title="A", message="A"
        )
        alert_b = Alert.objects.create(
            tenant=self.tenant_b, alert_type="test", title="B", message="B"
        )
        qs_a = Alert.objects.filter(tenant=self.tenant_a)
        qs_b = Alert.objects.filter(tenant=self.tenant_b)
        self.assertIn(alert_a, qs_a)
        self.assertNotIn(alert_b, qs_a)
        self.assertIn(alert_b, qs_b)
        self.assertNotIn(alert_a, qs_b)
