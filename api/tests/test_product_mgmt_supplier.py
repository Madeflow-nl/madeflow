"""Leverancier van een product via de beheer-API (docs/features/winkelpaginas.md).

Wat hier vastligt: de leverancier is te lezen, te zetten en te wissen; een leverancier van een
andere bakkerij of een inactieve leverancier wordt geweigerd; het formulier toont de keuzelijst.
"""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product
from sourcing.models import Supplier


class ProductLeverancierApiTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", is_active=True, vat_category=self.vat_laag
        )
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def test_lezen_zetten_en_wissen(self) -> None:
        self.assertIsNone(self.api.get(_url(self.meel.pk)).json()["supplier"])

        response = self.api.patch(_url(self.meel.pk), {"supplier": self.landgoud.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.meel.refresh_from_db()
        self.assertEqual(self.meel.supplier, self.landgoud)

        response = self.api.patch(_url(self.meel.pk), {"supplier": None}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.meel.refresh_from_db()
        self.assertIsNone(self.meel.supplier)

    def test_leverancier_van_andere_bakkerij_geweigerd(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.example")
        vreemd = Supplier.objects.create(tenant=ander, name="Vreemd")
        response = self.api.patch(_url(self.meel.pk), {"supplier": vreemd.pk}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("supplier", response.json())
        self.meel.refresh_from_db()
        self.assertIsNone(self.meel.supplier)

    def test_inactieve_leverancier_geweigerd(self) -> None:
        oud = Supplier.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        response = self.api.patch(_url(self.meel.pk), {"supplier": oud.pk}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_formulier_toont_actieve_leveranciers(self) -> None:
        Supplier.objects.create(tenant=self.tenant, name="Oud", is_active=False)
        self.client.force_login(self.user)
        resp = self.client.get("/products/nieuw/")
        self.assertContains(resp, "Van welke leverancier?")
        self.assertContains(
            resp, f'<option value="{self.landgoud.pk}">Landgoud</option>', html=True
        )
        self.assertNotContains(resp, ">Oud</option>")
