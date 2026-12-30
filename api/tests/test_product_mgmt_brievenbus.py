"""Productveld "past in brievenbuspakje" via de product-API (COMMIT_14b)."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product, ProductChangeLog, VatCategory


class ProductBrievenbusTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", is_active=True, vat_category=self.vat_laag
        )

    def test_lezen_en_schrijven(self) -> None:
        self.assertIsNone(self.api.get(_url(self.koffie.pk)).json()["brievenbus_per_pakje"])
        response = self.api.patch(_url(self.koffie.pk), {"brievenbus_per_pakje": 2}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.koffie.refresh_from_db()
        self.assertEqual(self.koffie.brievenbus_per_pakje, 2)
        self.assertTrue(ProductChangeLog.objects.filter(product=self.koffie).exists())

    def test_leeg_is_null(self) -> None:
        Product.objects.filter(pk=self.koffie.pk).update(brievenbus_per_pakje=3)
        self.api.patch(_url(self.koffie.pk), {"brievenbus_per_pakje": None}, format="json")
        self.koffie.refresh_from_db()
        self.assertIsNone(self.koffie.brievenbus_per_pakje)

    def test_nul_en_negatief_geweigerd(self) -> None:
        for waarde in (0, -1, 100):
            with self.subTest(waarde=waarde):
                response = self.api.patch(
                    _url(self.koffie.pk), {"brievenbus_per_pakje": waarde}, format="json"
                )
                self.assertEqual(response.status_code, 400)

    def test_product_andere_tenant_niet_te_wijzigen(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vat = VatCategory.objects.create(tenant=andere, name="Laag", slug="laag", rate="0.09")
        vreemd = Product.objects.create(tenant=andere, name="Vreemd", vat_category=vat)
        response = self.api.patch(_url(vreemd.pk), {"brievenbus_per_pakje": 2}, format="json")
        self.assertEqual(response.status_code, 404)
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.brievenbus_per_pakje)
