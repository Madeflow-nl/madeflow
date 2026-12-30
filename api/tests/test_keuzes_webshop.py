"""Webshop-catalogus en bestel-API lezen keuzes via de koppeling (PLAN_KEUZELIJSTEN COMMIT_07)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.test import override_settings
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from products.models import (
    Keuzelijst,
    Product,
    ProductCategory,
    ProductKeuzelijst,
    ProductOption,
    ProductPrice,
)

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class KeuzesInWebshopTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.api = APIClient()
        rij = ProductCategory.objects.create(
            tenant=self.tenant, name="IJs", is_active=True, show_in_webshop=True
        )
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        self.twee = ProductOption.objects.create(
            lijst=self.personen, name="2 personen", price_adjustment=Decimal("1.00")
        )
        self.producten = {}
        for naam in ("Coupe", "Wafel"):
            p = Product.objects.create(
                tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
            )
            p.categories.add(rij)
            ProductPrice.objects.create(
                product=p, category=self.price_category, price=Decimal("3.00")
            )
            ProductKeuzelijst.objects.create(
                tenant=self.tenant, product=p, lijst=self.personen, max=1
            )
            self.producten[naam] = p
        self.hoorntje = ProductOption.objects.create(
            product=self.producten["Coupe"], name="Hoorntje", price_adjustment=Decimal("0.50")
        )

    def _producten(self) -> dict[str, Any]:
        resp = self.api.get("/api/products/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return {p["name"]: p for p in resp.json()}

    def test_gedeelde_keuze_bij_beide_producten_met_btw_van_het_product(self) -> None:
        rijen = self._producten()
        self.assertEqual(
            [(o["name"], o["price_adjustment"]) for o in rijen["Wafel"]["options"]],
            [("2 personen", "1.09")],
        )
        self.assertEqual([o["name"] for o in rijen["Coupe"]["options"]], ["2 personen", "Hoorntje"])

    def test_uitgezette_keuze_niet_in_catalogus(self) -> None:
        self.twee.is_active = False
        self.twee.save()
        self.assertEqual(self._producten()["Wafel"]["options"], [])
