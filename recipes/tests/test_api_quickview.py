"""
Tests for QuickView hydration and calculate endpoint integration.

Verifies that recipe_detail_api returns hydration data via calculate(),
and that the calculate endpoints return hydration in the response.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)


class QuickViewHydrationTest(TestCase):
    """Test 1: QuickView response bevat hydratie."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="qv1", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="qv1", password="testpass")

        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="QV Hydration Test", final_weight=Decimal("800")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_quickview_has_hydration(self) -> None:
        response = self.client.get(reverse("recipes:api_recipe_detail", args=[self.recipe.id]))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # hydration key exists
        self.assertIn("hydration", data)
        hydration = data["hydration"]

        # total hydration
        self.assertIn("total_hydration", hydration)
        self.assertAlmostEqual(hydration["total_hydration"], 65.0, places=0)

        # component hydration list
        self.assertIn("component_hydration", hydration)
        self.assertEqual(len(hydration["component_hydration"]), 1)
        comp = hydration["component_hydration"][0]
        self.assertEqual(comp["recipe_name"], "QV Hydration Test")
        self.assertAlmostEqual(comp["hydration"], 65.0, places=0)


class QuickViewNoGramsTest(TestCase):
    """Test 2: QuickView response ingredient data komt uit DB, niet calculate()."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="qv2", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="qv2", password="testpass")

        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="QV No Grams Test", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("75"),
            is_flour=False,
            display_order=1,
        )

    def test_ingredients_from_db(self) -> None:
        """Ingredient percentages in QuickView come from DB, not calculate()."""
        response = self.client.get(reverse("recipes:api_recipe_detail", args=[self.recipe.id]))
        data = json.loads(response.content)

        # Percentages match DB values (not calculated grams)
        ings = data["ingredients"]
        self.assertEqual(len(ings), 2)

        bloem = next(i for i in ings if i["name"] == "Tarwebloem")
        self.assertEqual(bloem["percentage"], 100.0)

        water = next(i for i in ings if i["name"] == "Water / H2O")
        self.assertEqual(water["percentage"], 75.0)

        # Hydration is present and correct (75%)
        self.assertAlmostEqual(data["hydration"]["total_hydration"], 75.0, places=0)


class CalculateEndpointPctTest(TestCase):
    """Test 3: Calculate endpoint met pct-payload retourneert grammen + hydratie."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="calc1", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="calc1", password="testpass")


class CalculateByIdTest(TestCase):
    """Test 4: GET calculate endpoint gebruikt nieuwe calculate() functie."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="calc2", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="calc2", password="testpass")

        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Calc By ID Test",
            final_weight=Decimal("1000"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_calculate_by_id_has_hydration(self) -> None:
        response = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.recipe.id]),
            {"quantity": "1"},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Has total hydration in response
        self.assertIn("total_hydration", data)
        self.assertAlmostEqual(data["total_hydration"], 65.0, places=0)

        # Has total_water_weight
        self.assertIn("total_water_weight", data)
        self.assertGreater(data["total_water_weight"], 0)

        # Grams are correct
        self.assertAlmostEqual(data["total_dough_weight"], 1000.0, places=1)

        # Components have hydration
        self.assertTrue(len(data["components"]) > 0)
        self.assertIn("hydration", data["components"][0])

    def test_snelle_weergave_krijgt_procent_en_verlies_van_de_server(self) -> None:
        """R9d (slot 3): het % per ingrediënt en het verlies komen van de server, met dezelfde
        float-bewerking als het sjabloon vóór R9d (dus dezelfde weergave)."""
        data = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.recipe.id]),
            {"quantity": "1"},
        ).json()
        meel = data["total_flour_weight"]
        self.assertGreater(meel, 0)
        self.assertEqual(
            data["percentages_per_ingredient"],
            {k: v / meel * 100 for k, v in data["totals_per_ingredient"].items()},
        )
        self.assertEqual(data["loss_weight"], data["total_dough_weight"] - data["piece_weight"])


class CalculateNoFinalWeightTest(TestCase):
    """Test 5: Calculate endpoint for recipes without final_weight (child recipes).

    Verifies graceful degradation: returns 200 with scaled=false,
    percentages intact, composition structure present.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="nfw1", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="nfw1", password="testpass")

        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

        # Simple child recipe without final_weight
        self.child_recipe = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg zonder gewicht", final_weight=None
        )
        RecipeIngredient.objects.create(
            recipe=self.child_recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.child_recipe,
            ingredient=water,
            percentage=Decimal("50"),
            is_flour=False,
            display_order=1,
        )

    def test_calculate_no_final_weight_returns_200(self) -> None:
        """Calculate endpoint returns 200 instead of 400 for recipes without final_weight."""
        response = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.child_recipe.id]),
            {"quantity": "1"},
        )
        self.assertEqual(response.status_code, 200)

    def test_calculate_no_final_weight_scaled_false(self) -> None:
        """Response contains scaled=false when final_weight is missing."""
        response = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.child_recipe.id]),
            {"quantity": "1"},
        )
        data = json.loads(response.content)
        self.assertFalse(data["scaled"])

    def test_calculate_no_final_weight_has_percentages(self) -> None:
        """Response contains ingredients with correct percentages."""
        response = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.child_recipe.id]),
            {"quantity": "1"},
        )
        data = json.loads(response.content)
        self.assertTrue(len(data["components"]) > 0)

        comp = data["components"][0]
        self.assertTrue(len(comp["ingredients"]) > 0)

        bloem = next(i for i in comp["ingredients"] if i["ingredient_name"] == "Tarwebloem")
        self.assertEqual(bloem["percentage"], 100.0)

        water = next(i for i in comp["ingredients"] if i["ingredient_name"] == "Water / H2O")
        self.assertEqual(water["percentage"], 50.0)

    def test_calculate_with_final_weight_scaled_true(self) -> None:
        """Regression: recipes with final_weight still return scaled=true."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Normaal recept",
            final_weight=Decimal("800"),
        )
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        response = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[recipe.id]),
            {"quantity": "1"},
        )
        data = json.loads(response.content)
        self.assertTrue(data["scaled"])


class CalculateNoFinalWeightCompositionTest(TestCase):
    """Test 6: Calculate endpoint for composite child recipes without final_weight.

    Verifies composition structure is present in the response.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="nfw2", password="testpass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="nfw2", password="testpass")

        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

        # Sub-child: a simple voordeeg
        self.sub_child = Recipe.objects.create(tenant=self.tenant, name="Desem", final_weight=None)
        RecipeIngredient.objects.create(
            recipe=self.sub_child,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.sub_child,
            ingredient=water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Composite child without final_weight
        self.composite_child = Recipe.objects.create(
            tenant=self.tenant, name="Samengesteld voordeeg", final_weight=None
        )
        RecipeIngredient.objects.create(
            recipe=self.composite_child,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.composite_child,
            ingredient=water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.composite_child,
            child_recipe=self.sub_child,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )

    def test_composite_child_has_components(self) -> None:
        """Composite child recipe returns multiple components in response."""
        response = self.client.get(
            reverse(
                "recipes:api_recipe_calculate_by_id",
                args=[self.composite_child.id],
            ),
            {"quantity": "1"},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertFalse(data["scaled"])

        # Should have at least 2 components: the parent + the sub-child
        self.assertGreaterEqual(len(data["components"]), 2)
        names = [c["recipe_name"] for c in data["components"]]
        self.assertIn("Desem", names)
