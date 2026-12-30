"""Backoffice-picker en kassa-productlijst lezen keuzes via de koppeling (PLAN_KEUZELIJSTEN COMMIT_06)."""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from orders.services.picker_query import get_picker_products_page
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class KeuzesInPickerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        self.twee = ProductOption.objects.create(
            lijst=self.personen, name="2 personen", getal=2, price_adjustment=Decimal("1.00")
        )
        self.producten = []
        for naam in ("Coupe", "Wafel"):
            p = Product.objects.create(tenant=self.tenant, name=naam, vat_category=self.vat_laag)
            ProductPrice.objects.create(
                product=p, category=self.price_category, price=Decimal("3.00")
            )
            ProductKeuzelijst.objects.create(
                tenant=self.tenant, product=p, lijst=self.personen, max=1
            )
            self.producten.append(p)
        self.eigen = ProductOption.objects.create(product=self.producten[0], name="Hoorntje")

    def test_picker_toont_gedeelde_keuze_bij_beide_producten(self) -> None:
        data = get_picker_products_page(self.tenant, "", 1, 50, None)
        opties = {p["name"]: [o["name"] for o in p["options"]] for p in data["products"]}
        self.assertEqual(opties["Coupe"], ["2 personen", "Hoorntje"])
        self.assertEqual(opties["Wafel"], ["2 personen"])
        [coupe] = [p for p in data["products"] if p["name"] == "Coupe"]
        self.assertEqual(coupe["options"][0]["price_adjustment"], "1.00")
        self.assertEqual(coupe["options"][0]["price_adjustment_incl"], "1.09")

    def test_pos_productlijst_toont_gedeelde_keuze(self) -> None:
        response = self.client.get(reverse("orders:pos_products"))
        self.assertEqual(response.status_code, 200)
        rijen = {p["name"]: p for p in response.json()}
        self.assertEqual([o["name"] for o in rijen["Wafel"]["options"]], ["2 personen"])
        self.assertIn(self.price_category.slug, rijen["Wafel"]["options"][0]["price_adjustments"])
