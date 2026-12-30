"""Productschakelaar "retourneerbaar" via de product-API (COMMIT_29b)."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product, ProductChangeLog, VatCategory


class ProductRetourneerbaarTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(
            tenant=self.tenant, name="Roggedesem", is_active=True, vat_category=self.vat_laag
        )

    def test_lezen_en_uitzetten(self) -> None:
        self.assertTrue(self.api.get(_url(self.desem.pk)).json()["retourneerbaar"])
        response = self.api.patch(_url(self.desem.pk), {"retourneerbaar": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.desem.refresh_from_db()
        self.assertFalse(self.desem.retourneerbaar)
        self.assertTrue(ProductChangeLog.objects.filter(product=self.desem).exists())

    def test_product_andere_tenant_niet_te_wijzigen(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vat = VatCategory.objects.create(tenant=andere, name="Laag", slug="laag", rate="0.09")
        vreemd = Product.objects.create(tenant=andere, name="Vreemd", vat_category=vat)
        response = self.api.patch(_url(vreemd.pk), {"retourneerbaar": False}, format="json")
        self.assertEqual(response.status_code, 404)
        vreemd.refresh_from_db()
        self.assertTrue(vreemd.retourneerbaar)
