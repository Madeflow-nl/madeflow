"""Tests that verify TwoTenantTestCase works and cross-tenant isolation holds."""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings

from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from products.models import Product, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class TwoTenantBaseTests(TwoTenantTestCase):
    """Verify the TwoTenantTestCase fixtures are correct."""

    def test_two_distinct_tenants(self) -> None:
        self.assertNotEqual(self.tenant.pk, self.other_tenant.pk)

    def test_customers_on_different_tenants(self) -> None:
        self.assertEqual(self.customer.tenant, self.tenant)
        self.assertEqual(self.other_customer.tenant, self.other_tenant)

    def test_users_on_different_tenants(self) -> None:
        self.assertNotEqual(self.user.pk, self.other_user.pk)

    def test_price_categories_on_different_tenants(self) -> None:
        self.assertEqual(self.price_category.tenant, self.tenant)
        self.assertEqual(self.other_price_category.tenant, self.other_tenant)


@override_settings(ALLOWED_HOSTS=["*"])
class ProductTenantIsolationTests(TwoTenantTestCase):
    """Products from tenant A must not appear in tenant B queries."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Croissant A",
            sku="A-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product_a,
            category=self.price_category,
            price=Decimal("3.50"),
            is_available=True,
        )
        self.product_b = Product.objects.create(
            tenant=self.other_tenant,
            name="Croissant B",
            sku="B-001",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product_b,
            category=self.other_price_category,
            price=Decimal("4.00"),
            is_available=True,
        )

    def test_for_tenant_excludes_other(self) -> None:
        qs = Product.objects.for_tenant(self.tenant)
        self.assertIn(self.product_a, qs)
        self.assertNotIn(self.product_b, qs)

    def test_product_api_only_own_tenant(self) -> None:
        resp = self.client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        names = {p["name"] for p in resp.data}  # type: ignore[attr-defined]
        self.assertIn("Croissant A", names)
        self.assertNotIn("Croissant B", names)

    def test_product_api_other_tenant(self) -> None:
        resp = self.other_client.get("/api/products/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        names = {p["name"] for p in resp.data}  # type: ignore[attr-defined]
        self.assertIn("Croissant B", names)
        self.assertNotIn("Croissant A", names)


@override_settings(ALLOWED_HOSTS=["*"])
class LocationTenantIsolationTests(TwoTenantTestCase):
    """Pickup locations must be tenant-scoped."""

    def setUp(self) -> None:
        super().setUp()
        self.loc_a = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            is_active=True,
        )
        self.loc_b = PickupLocation.objects.create(
            tenant=self.other_tenant,
            name="Winkel B",
            is_active=True,
        )

    def test_for_tenant_excludes_other(self) -> None:
        qs = PickupLocation.objects.for_tenant(self.tenant)
        self.assertIn(self.loc_a, qs)
        self.assertNotIn(self.loc_b, qs)

    def test_location_api_only_own_tenant(self) -> None:
        resp = self.client.get("/api/pickup-locations/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        names = {loc["name"] for loc in resp.data}  # type: ignore[attr-defined]
        self.assertIn("Winkel A", names)
        self.assertNotIn("Winkel B", names)


@override_settings(ALLOWED_HOSTS=["*"])
class OrderCreateTenantIsolationTests(TwoTenantTestCase):
    """Order creation must reject products from other tenants."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Brood A",
            sku="A-002",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product_a,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        self.product_b = Product.objects.create(
            tenant=self.other_tenant,
            name="Brood B",
            sku="B-002",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product_b,
            category=self.other_price_category,
            price=Decimal("6.00"),
            is_available=True,
        )
        self.loc_a = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel A",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )

    def _order_payload(self, product_id: int) -> dict[str, object]:
        import datetime

        today = datetime.date.today()
        # Find next weekday
        pickup = today + datetime.timedelta(days=(7 - today.weekday()) % 7 + 1)
        return {
            "customer_name": "Test",
            "customer_email": "test@test.nl",
            "customer_phone": "0612345678",
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": pickup.isoformat(),
            "pickup_location_id": self.loc_a.pk,
            "lines": [{"product_id": product_id, "quantity": 1}],
        }

    def test_order_with_other_tenant_product_rejected(self) -> None:
        """Product from tenant B must be rejected when ordering on tenant A."""
        from rest_framework.test import APIClient

        api = APIClient()
        resp = api.post(
            "/api/orders/",
            self._order_payload(self.product_b.pk),
            format="json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        # Should fail: product not found for this tenant
        self.assertGreaterEqual(resp.status_code, 400, resp.data)

    def test_order_with_nonexistent_product_rejected(self) -> None:
        """Non-existent product ID must be rejected."""
        from rest_framework.test import APIClient

        api = APIClient()
        resp = api.post(
            "/api/orders/",
            self._order_payload(999999),
            format="json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertGreaterEqual(resp.status_code, 400, resp.data)
