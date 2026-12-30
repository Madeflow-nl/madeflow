"""Kaart Keuzelijsten in het productformulier (PLAN_KEUZELIJSTEN COMMIT_19)."""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption


class KeuzesKaartTests(MadeFlowTestCase):
    def test_kaart_staat_in_het_productformulier(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="IJs")
        html = self.client.get(reverse("products:edit", args=[product.pk])).content.decode()
        for stuk in ('x-data="productKeuzes()"', "js/product-keuzes.js", "Opties"):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, html)

    def test_api_meldt_eigen_lijst_en_gedeelde_lijst(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="IJs")
        ProductOption.objects.create(product=product, name="Hoorntje")
        gedeeld = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=product, lijst=gedeeld)
        rijen = self.client.get(f"/api/products/manage/{product.pk}/keuzelijsten/").json()
        self.assertEqual(
            sorted((r["lijst_naam"], r["eigen"]) for r in rijen),
            [("Opties", True), ("Smaken", False)],
        )
        lijsten = {lijst["naam"]: lijst for lijst in self.client.get("/api/keuzelijsten/").json()}
        self.assertEqual(lijsten["Opties"]["eigen_product"], product.pk)
        self.assertIsNone(lijsten["Smaken"]["eigen_product"])
