"""Tests voor de ratelimit op de publieke catalogus-endpoints.

De drie publieke `ListAPIView`-klassen in ``api/views/webshop_catalog.py``
(`/api/products/`, `/api/categories/`, `/api/pickup-locations/`) zijn AllowAny
met de projectstandaard-rem (`@ratelimit` 30/min/IP, `block=True`). Deze tests
borgen (a) dat één normale GET niet geblokkeerd wordt en (b) dat elk van de drie
klassen de rem daadwerkelijk draagt (403 bij overschrijding).
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from core.models import Tenant
from orders.models import PickupLocation
from products.models import Product, ProductCategory

ENDPOINTS = ("/api/products/", "/api/categories/", "/api/pickup-locations/")


class _CatalogSetupMixin:
    """Gedeelde fixture: tenant pk=1 + zichtbare categorie/product + locatie."""

    def setUp(self) -> None:
        self.client = APIClient()
        cache.clear()
        self.tenant = Tenant.objects.get(pk=1)
        self.category = ProductCategory.objects.create(
            name="Brood", slug="brood", is_active=True, show_in_webshop=True, tenant=self.tenant
        )
        # Categorie moet een actief product hebben om in de lijst te verschijnen.
        self.product = Product.objects.create(name="Croissant", is_active=True, tenant=self.tenant)
        self.product.categories.add(self.category)
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )


@override_settings(RATELIMIT_ENABLE=False)
class CatalogRateLimitHappyPathTest(_CatalogSetupMixin, TestCase):
    """Eén normale GET op elk endpoint geeft 200 (rem blokkeert legitiem verkeer niet)."""

    def test_products_returns_200(self) -> None:
        self.assertEqual(self.client.get("/api/products/").status_code, 200)

    def test_categories_returns_200(self) -> None:
        self.assertEqual(self.client.get("/api/categories/").status_code, 200)

    def test_pickup_locations_returns_200(self) -> None:
        self.assertEqual(self.client.get("/api/pickup-locations/").status_code, 200)


@override_settings(RATELIMIT_ENABLE=True)
class CatalogRateLimitBlocksTest(_CatalogSetupMixin, TestCase):
    """Bij overschrijding van 30/min slaat de rem aan (403 via block=True) per endpoint.

    Bewijst dat elk van de drie klassen de decorator daadwerkelijk draagt; elke
    view heeft een eigen rate-bucket, dus de endpoints worden los getoetst.
    """

    def _assert_blocks(self, url: str) -> None:
        cache.clear()
        statuses = [self.client.get(url).status_code for _ in range(31)]
        self.assertEqual(statuses[0], 200, f"eerste GET op {url} moet 200 zijn")
        self.assertIn(403, statuses, f"{url} moet 403 geven na overschrijding van 30/min")

    def test_products_blocks_after_threshold(self) -> None:
        self._assert_blocks("/api/products/")

    def test_categories_blocks_after_threshold(self) -> None:
        self._assert_blocks("/api/categories/")

    def test_pickup_locations_blocks_after_threshold(self) -> None:
        self._assert_blocks("/api/pickup-locations/")
