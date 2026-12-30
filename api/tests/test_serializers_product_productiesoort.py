"""Soort en gang per product via de product-API (PLAN_BONPRINTERS C6, ADR-0024)."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from kassa.models import ProductieSoort
from products.models import Product


class ProductProductiesoortTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", is_active=True, vat_category=self.vat_laag
        )
        self.bar = ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")

    def test_lezen_en_schrijven(self) -> None:
        data = self.api.get(_url(self.koffie.pk)).json()
        self.assertEqual((data["productie_soort"], data["gang"]), (None, 1))
        response = self.api.patch(
            _url(self.koffie.pk), {"productie_soort": self.bar.pk, "gang": 2}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.koffie.refresh_from_db()
        self.assertEqual((self.koffie.productie_soort, self.koffie.gang), (self.bar, 2))
        self.api.patch(_url(self.koffie.pk), {"productie_soort": None}, format="json")
        self.koffie.refresh_from_db()
        self.assertIsNone(self.koffie.productie_soort)

    def test_soort_van_andere_bakkerij_geweigerd(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vreemd = ProductieSoort.objects.create(tenant=andere, naam="Bar")
        response = self.api.patch(
            _url(self.koffie.pk), {"productie_soort": vreemd.pk}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.koffie.refresh_from_db()
        self.assertIsNone(self.koffie.productie_soort)

    def test_gang_buiten_1_tot_9_geweigerd(self) -> None:
        for gang in (0, 10):
            with self.subTest(gang=gang):
                response = self.api.patch(_url(self.koffie.pk), {"gang": gang}, format="json")
                self.assertEqual(response.status_code, 400)
