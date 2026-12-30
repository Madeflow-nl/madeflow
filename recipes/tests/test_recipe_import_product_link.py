"""Tests voor het klaar-scherm-endpoint: een aangemaakt hoofdrecept aan bestaande producten
koppelen + de allergenen erin syncen (tenant-veilig, fail-closed)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.models_import import RecipeImport


class LinkProductTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.superuser = User.objects.create_superuser("lp_super", "lp@x.nl", "pw123456")
        self.su = Client()
        self.su.force_login(self.superuser)
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="x.xlsx",
            source_file="tenants/x/recipe_imports/a.xlsx",
            kind="excel",
            status="confirmed",
            raw_parse={"recipes": [], "components": [], "children": [], "flags": []},
        )
        self.url = reverse("recipes:recipe_import_link_product", args=[self.imp.pk])
        # Een aangemaakt hoofdrecept met een gluten-ingredient.
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Speltbrood")
        ing, _ = Ingredient.objects.get_or_create(tenant=self.tenant, name="Speltbloem-test")
        ing.allergens = ["gluten"]
        ing.save(update_fields=["allergens"])
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=ing,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.su.post(self.url, data=json.dumps(payload), content_type="application/json")

    def test_koppelt_recept_aan_product_en_synct_allergenen(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Speltbrood heel")

        resp = self._post({"recipe_id": self.recipe.pk, "product_ids": [product.pk]})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["linked"], ["Speltbrood heel"])
        self.assertIn("gluten", body["allergens"])
        product.refresh_from_db()
        self.assertEqual(product.recipe_id, self.recipe.pk)
        self.assertEqual(product.allergens, ["gluten"])

    def test_meerdere_producten_in_een_keer(self) -> None:
        p1 = Product.objects.create(tenant=self.tenant, name="Speltbrood heel")
        p2 = Product.objects.create(tenant=self.tenant, name="Speltbrood half")

        resp = self._post({"recipe_id": self.recipe.pk, "product_ids": [p1.pk, p2.pk]})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(set(resp.json()["linked"]), {"Speltbrood heel", "Speltbrood half"})
        p1.refresh_from_db()
        p2.refresh_from_db()
        self.assertEqual(p1.recipe_id, self.recipe.pk)
        self.assertEqual(p2.recipe_id, self.recipe.pk)

    def test_koppelen_zonder_overnemen_synct_allergenen_niet(self) -> None:
        # sync_content=False: alleen koppelen; de product-eigen allergenen blijven staan, niet
        # overschreven met de recept-allergenen.
        product = Product.objects.create(
            tenant=self.tenant, name="Speltbrood heel", allergens=["soja"]
        )

        resp = self._post(
            {"recipe_id": self.recipe.pk, "product_ids": [product.pk], "sync_content": False}
        )

        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.recipe_id, self.recipe.pk)  # wel gekoppeld
        # De recept-allergeen (gluten) is NIET overgenomen; het product hield z'n eigen allergeen.
        self.assertNotIn("gluten", product.allergens)
        self.assertTrue(product.allergens)

    def test_cross_tenant_product_geweigerd(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Andermans brood")

        resp = self._post({"recipe_id": self.recipe.pk, "product_ids": [other.pk]})

        self.assertEqual(resp.status_code, 400)
        other.refresh_from_db()
        self.assertIsNone(other.recipe_id)  # niets gekoppeld (fail-closed)

    def test_onbekend_recept_geweigerd(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Speltbrood heel")

        resp = self._post({"recipe_id": 999999, "product_ids": [product.pk]})

        self.assertEqual(resp.status_code, 400)
        product.refresh_from_db()
        self.assertIsNone(product.recipe_id)

    def test_lege_productkeuze_geweigerd(self) -> None:
        resp = self._post({"recipe_id": self.recipe.pk, "product_ids": []})
        self.assertEqual(resp.status_code, 400)
