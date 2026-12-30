"""Tests voor short_description + description fallback in WebshopProductSerializer (COMMIT_2).

Webshop product-API levert beide velden als SerializerMethodField via de
``Product.effective_*`` properties. Fallback-gedrag is ook in JSON consistent
zodat de tile (short) en het detail-paneel (long) zonder lege strings draaien.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice


class WebshopProductDescriptionSerializerTests(TestCase):
    """short_description en description fallback-gedrag in webshop catalogus API."""

    LONG_TEXT = (
        "Ons huisgemaakte volkorenbrood wordt elke ochtend vers gebakken met biologisch "
        "tarwemeel uit de regio. We voegen geen suikers of bewaarmiddelen toe en gebruiken "
        "een lange rijstijd voor een vollere smaak. Lekker bij ontbijt, lunch en avondeten."
    )

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail = PriceCategory.objects.get(slug="retail")

    def _make_product(self, *, short: str = "", long: str = "") -> Product:
        product = Product.objects.create(
            name="Brood",
            sku=f"BR{Product.objects.count() + 1:03d}",
            is_active=True,
            tenant=self.tenant,
            short_description=short,
            description=long,
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("4.50"))
        return product

    def _get_product_data(self, product: Product) -> dict[str, Any]:
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return next(p for p in response.json() if p["id"] == product.id)

    def test_alleen_short_propageert_naar_description(self) -> None:
        product = self._make_product(short="Kort")
        data = self._get_product_data(product)
        self.assertEqual(data["short_description"], "Kort")
        self.assertEqual(data["description"], "Kort")

    def test_alleen_long_truncate_in_short(self) -> None:
        product = self._make_product(long=self.LONG_TEXT)
        data = self._get_product_data(product)
        short = data["short_description"]
        self.assertTrue(short.endswith(" ..."))
        self.assertLessEqual(len(short), 164)  # 160 cap + " ..." suffix
        self.assertEqual(data["description"], self.LONG_TEXT)

    def test_beide_invuld_houdt_bronnen_gescheiden(self) -> None:
        product = self._make_product(short="Korte tile-tekst.", long=self.LONG_TEXT)
        data = self._get_product_data(product)
        self.assertEqual(data["short_description"], "Korte tile-tekst.")
        self.assertEqual(data["description"], self.LONG_TEXT)

    def test_beide_leeg_levert_lege_strings(self) -> None:
        product = self._make_product()
        data = self._get_product_data(product)
        self.assertEqual(data["short_description"], "")
        self.assertEqual(data["description"], "")
