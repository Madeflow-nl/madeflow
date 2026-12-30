"""Tests voor custom_text-velden in WebshopProductSerializer (COMMIT_4b).

Webshop product-API exposeert `allows_custom_text`, `custom_text_fee` en
`effective_custom_text_max_chars` zodat de detail-pane (slide-up sheet) deze
velden kan tonen + char-counter kan binden. Geen N+1: queryset doet
`select_related('tenant')`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice


class WebshopProductCustomTextSerializerTests(TestCase):
    """Drie nieuwe velden in de webshop-product-API."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")
        self.product = Product.objects.create(
            name="Chocoladetaart",
            sku="CT01",
            is_active=True,
            tenant=self.tenant,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.retail_category,
            price=Decimal("24.50"),
        )

    def _get_product_data(self) -> dict[str, Any]:
        response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return next(p for p in response.json() if p["id"] == self.product.id)

    def test_allows_custom_text_in_response(self) -> None:
        """allows_custom_text=True wordt geserialiseerd."""
        data = self._get_product_data()
        self.assertTrue(data["allows_custom_text"])

    def test_custom_text_fee_in_response(self) -> None:
        """custom_text_fee=2.50 wordt geserialiseerd als string."""
        data = self._get_product_data()
        self.assertEqual(str(data["custom_text_fee"]), "2.50")

    def test_effective_max_chars_falls_back_to_tenant_default(self) -> None:
        """Zonder per-product override valt effective terug op tenant-default."""
        self.tenant.default_custom_text_max_chars = 30
        self.tenant.save()
        data = self._get_product_data()
        self.assertEqual(data["effective_custom_text_max_chars"], 30)

    def test_effective_max_chars_uses_product_override(self) -> None:
        """Per-product override wint van tenant-default."""
        self.tenant.default_custom_text_max_chars = 30
        self.tenant.save()
        self.product.custom_text_max_chars = 75
        self.product.save()
        data = self._get_product_data()
        self.assertEqual(data["effective_custom_text_max_chars"], 75)

    def test_default_state_product_without_custom_text(self) -> None:
        """Product met allows_custom_text=False heeft velden maar allows=False."""
        plain = Product.objects.create(
            name="Volkorenbrood", sku="VK01", is_active=True, tenant=self.tenant
        )
        ProductPrice.objects.create(
            product=plain, category=self.retail_category, price=Decimal("4.50")
        )
        response = self.client.get("/api/products/")
        data = next(p for p in response.json() if p["id"] == plain.id)
        self.assertFalse(data["allows_custom_text"])
        self.assertIsNone(data["custom_text_fee"])
        # effective max_chars valt nog steeds terug op tenant-default.
        self.assertEqual(
            data["effective_custom_text_max_chars"], self.tenant.default_custom_text_max_chars
        )
