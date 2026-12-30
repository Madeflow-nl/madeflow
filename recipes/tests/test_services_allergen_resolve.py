"""Tests voor het in-context oplossen van het allergenen-vinkje (✗) in de receptenlijst.

Dekt de service `unconfirmed_allergen_ingredients` (recursief + dedup), de fail-safe
`mark_ingredients_allergen_free` (slaat regels met allergenen over), en de twee endpoints
(allergen-status + bulk markeren). Achtergrond: `allergen_free` = "bewust geen allergenen,
gecontroleerd"; het ✗ betekent "nog niet elke regel gecontroleerd".
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.ingredient_crud import mark_ingredients_allergen_free
from recipes.services.recipe_allergens import unconfirmed_allergen_ingredients


class AllergenResolveServiceTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="ar1", password="testpass")
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="ARbloem", category="bloem", allergens=["gluten"]
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="ARwater", category="vloeistof"
        )
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="ARzout", category="zout")
        self.gist = Ingredient.objects.create(
            tenant=self.tenant, name="ARgist", category="overig", allergen_free=True
        )

    def _recipe(self, name: str, ings: list[Ingredient]) -> Recipe:
        recipe = Recipe.objects.create(tenant=self.tenant, name=name, final_weight=Decimal("500"))
        for i, ing in enumerate(ings):
            RecipeIngredient.objects.create(
                recipe=recipe,
                ingredient=ing,
                percentage=Decimal("10"),
                is_flour=False,
                display_order=i,
            )
        return recipe

    def test_unconfirmed_lijst_alleen_ongecontroleerde(self) -> None:
        recipe = self._recipe("ARbrood", [self.bloem, self.water, self.zout, self.gist])
        names = {u["name"] for u in unconfirmed_allergen_ingredients(recipe)}
        # bloem heeft allergeen, gist is vrij-gemarkeerd -> niet in de lijst; water + zout wel.
        self.assertEqual(names, {"ARwater", "ARzout"})

    def test_unconfirmed_recurseert_in_subrecept_en_dedupt(self) -> None:
        sub = self._recipe("ARvoordeeg", [self.water])
        parent = self._recipe("ARhoofd", [self.bloem, self.water])
        RecipeComposition.objects.create(parent_recipe=parent, child_recipe=sub, display_order=0)

        names = [u["name"] for u in unconfirmed_allergen_ingredients(parent)]

        # water zit zowel direct als in het subrecept, maar verschijnt 1x (dedup op id).
        self.assertEqual(names, ["ARwater"])

    def test_mark_slaat_regels_met_allergenen_over(self) -> None:
        marked = mark_ingredients_allergen_free(
            self.tenant, [self.bloem.id, self.water.id, self.zout.id], user=self.user
        )

        self.bloem.refresh_from_db()
        self.water.refresh_from_db()
        self.zout.refresh_from_db()
        self.assertEqual(marked, 2)  # water + zout
        self.assertTrue(self.water.allergen_free)
        self.assertTrue(self.zout.allergen_free)
        self.assertFalse(self.bloem.allergen_free)  # had een allergeen -> fail-safe overgeslagen

    def test_mark_negeert_onbekende_id(self) -> None:
        marked = mark_ingredients_allergen_free(
            self.tenant, [self.water.id, 999999], user=self.user
        )
        self.assertEqual(marked, 1)


class AllergenResolveEndpointTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="ar2", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        self.client = Client()
        self.client.login(username="ar2", password="testpass")

        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="EPwater", category="vloeistof"
        )
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="EPbloem", category="bloem", allergens=["gluten"]
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="EPbrood", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )

    def test_allergen_status_geeft_ongecontroleerde(self) -> None:
        resp = self.client.get(reverse("recipes:api_recipe_allergen_status", args=[self.recipe.id]))
        self.assertEqual(resp.status_code, 200)
        names = [u["name"] for u in resp.json()["unconfirmed"]]
        self.assertEqual(names, ["EPwater"])  # bloem heeft allergeen -> niet in de lijst

    def test_allergen_status_onbekend_recept_404(self) -> None:
        resp = self.client.get(reverse("recipes:api_recipe_allergen_status", args=[999999]))
        self.assertEqual(resp.status_code, 404)

    def test_mark_endpoint_markeert_alleen_zonder_allergeen(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_mark_allergen_free"),
            data=json.dumps({"ingredient_ids": [self.water.id, self.bloem.id]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["marked"], 1)  # alleen water
        self.water.refresh_from_db()
        self.assertTrue(self.water.allergen_free)

    def test_mark_endpoint_lege_lijst_400(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_mark_allergen_free"),
            data=json.dumps({"ingredient_ids": []}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
