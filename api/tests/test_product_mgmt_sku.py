"""Dubbele SKU via de product-API: nette 400 in plaats van een 500."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product, VatCategory

MANAGE = "/api/products/manage/"


class ProductSkuUniekTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.bonen = Product.objects.create(
            tenant=self.tenant, name="Bonen", sku="WON-BONEN", vat_category=self.vat_laag
        )

    def test_nieuw_product_met_bestaande_sku_geeft_400(self) -> None:
        response = self.api.post(
            MANAGE,
            {"name": "Bonen 2", "sku": "WON-BONEN", "vat_category": self.vat_laag.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("sku", response.json())
        self.assertEqual(Product.objects.filter(tenant=self.tenant, sku="WON-BONEN").count(), 1)

    def test_eigen_sku_opnieuw_opslaan_mag(self) -> None:
        response = self.api.patch(
            _url(self.bonen.pk), {"sku": "WON-BONEN", "name": "Bonen"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)

    def test_sku_van_ander_product_overnemen_geeft_400(self) -> None:
        rijst = Product.objects.create(
            tenant=self.tenant, name="Rijst", sku="WON-RIJST", vat_category=self.vat_laag
        )
        response = self.api.patch(_url(rijst.pk), {"sku": "WON-BONEN"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        rijst.refresh_from_db()
        self.assertEqual(rijst.sku, "WON-RIJST")

    def test_lege_sku_wordt_automatisch(self) -> None:
        response = self.api.post(
            MANAGE, {"name": "Linzen", "sku": "", "vat_category": self.vat_laag.pk}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(Product.objects.get(pk=response.json()["id"]).sku)

    def test_zelfde_sku_bij_andere_tenant_mag(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vat = VatCategory.objects.create(tenant=andere, name="Laag", slug="laag", rate="0.09")
        Product.objects.create(tenant=andere, name="Vreemd", sku="WON-LINZEN", vat_category=vat)
        response = self.api.post(
            MANAGE,
            {"name": "Linzen", "sku": "WON-LINZEN", "vat_category": self.vat_laag.pk},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
