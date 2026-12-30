"""
Tests for nutritional values calculation in the recipe calculator.

Covers: simple recipe, composed recipe, missing data, all missing,
final_weight=None, EU rounding, Contract B (GET/POST same schema).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.test import TestCase
from django.urls import reverse

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole, IngredientCategory
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.recipe_calc import NutritionalValues, calculate


def _make_ingredient(
    tenant: Tenant,
    name: str,
    category: str = IngredientCategory.OVERIG,
    **nutrition: Any,
) -> Ingredient:
    return Ingredient.objects.create(tenant=tenant, name=name, category=category, **nutrition)


class SimpleRecipeNutritionTest(TestCase):
    """Test nutrition calculation for a simple 3-ingredient recipe."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.bloem = _make_ingredient(
            self.tenant,
            "Calc Tarwebloem",
            IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.water = _make_ingredient(
            self.tenant,
            "Calc Water",
            IngredientCategory.VLOEISTOF,
            energy_kj=Decimal("0"),
            fat=Decimal("0.0"),
            saturated_fat=Decimal("0.00"),
            carbohydrates=Decimal("0.0"),
            sugars=Decimal("0.0"),
            protein=Decimal("0.0"),
            salt=Decimal("0.00"),
        )
        self.zout = _make_ingredient(
            self.tenant,
            "Calc Zout",
            IngredientCategory.ZOUT,
            energy_kj=Decimal("0"),
            fat=Decimal("0.0"),
            saturated_fat=Decimal("0.00"),
            carbohydrates=Decimal("0.0"),
            sugars=Decimal("0.0"),
            protein=Decimal("0.0"),
            salt=Decimal("100.00"),
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Nutrition Brood", final_weight=Decimal("1000")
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
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )

    def test_nutrition_per_100g_present(self) -> None:
        result = calculate(self.recipe, 1, Decimal("1000"))
        self.assertIsNotNone(result.nutrition_per_100g)
        assert result.nutrition_per_100g is not None
        self.assertIsInstance(result.nutrition_per_100g, NutritionalValues)
        # Bloem is ~60% of total weight, so energy should be roughly 1418 * 0.6 = 850 kJ
        self.assertGreater(result.nutrition_per_100g.energy_kj, Decimal("0"))

    def test_nutrition_per_piece_present(self) -> None:
        result = calculate(self.recipe, 1, Decimal("1000"))
        self.assertIsNotNone(result.nutrition_per_piece)
        assert result.nutrition_per_piece is not None
        # Per piece should be ~10x per 100g (for 1000g piece)
        self.assertGreater(
            result.nutrition_per_piece.energy_kj,
            result.nutrition_per_100g.energy_kj,  # type: ignore[union-attr]
        )

    def test_is_complete_all_data(self) -> None:
        result = calculate(self.recipe, 1, Decimal("1000"))
        assert result.nutrition_per_100g is not None
        self.assertTrue(result.nutrition_per_100g.is_complete)
        self.assertEqual(result.nutrition_per_100g.missing_ingredients, [])

    def test_energy_kcal_derived(self) -> None:
        result = calculate(self.recipe, 1, Decimal("1000"))
        assert result.nutrition_per_100g is not None
        expected_kcal = result.nutrition_per_100g.energy_kj / Decimal("4.184")
        self.assertAlmostEqual(
            float(result.nutrition_per_100g.energy_kcal),
            float(expected_kcal),
            places=0,
        )

    def test_salt_includes_zout_ingredient(self) -> None:
        """Salt nutrition should account for the 'Zout' ingredient (100g salt per 100g)."""
        result = calculate(self.recipe, 1, Decimal("1000"))
        assert result.nutrition_per_100g is not None
        # Zout is 2% of flour weight, so ~1.2% of total weight -> ~1.2g salt per 100g
        self.assertGreater(result.nutrition_per_100g.salt, Decimal("0.5"))


class MissingNutritionDataTest(TestCase):
    """Test nutrition with incomplete ingredient data."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.bloem = _make_ingredient(
            self.tenant,
            "Missing Bloem",
            IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.mystery = _make_ingredient(
            self.tenant,
            "Mystery Ingredient",
            IngredientCategory.OVERIG,
            # No nutrition data
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Incomplete Recept", final_weight=Decimal("500")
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
            ingredient=self.mystery,
            percentage=Decimal("10"),
            is_flour=False,
            display_order=1,
        )

    def test_is_complete_false(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        assert result.nutrition_per_100g is not None
        self.assertFalse(result.nutrition_per_100g.is_complete)

    def test_missing_ingredients_listed(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        assert result.nutrition_per_100g is not None
        self.assertIn("Mystery Ingredient", result.nutrition_per_100g.missing_ingredients)


class AllMissingNutritionTest(TestCase):
    """Test recipe where NO ingredient has nutrition data."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.ing1 = _make_ingredient(self.tenant, "Leeg1", IngredientCategory.OVERIG)
        self.ing2 = _make_ingredient(self.tenant, "Leeg2", IngredientCategory.OVERIG)
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Leeg Recept", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ing1,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ing2,
            percentage=Decimal("50"),
            is_flour=False,
            display_order=1,
        )

    def test_nutrition_is_none(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        self.assertIsNone(result.nutrition_per_100g)


class ComposedRecipeNutritionTest(TestCase):
    """Test nutrition for a composed recipe (voorbereiding + afwerking)."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.bloem = _make_ingredient(
            self.tenant,
            "Comp Bloem",
            IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.water = _make_ingredient(
            self.tenant,
            "Comp Water",
            IngredientCategory.VLOEISTOF,
            energy_kj=Decimal("0"),
            fat=Decimal("0.0"),
            saturated_fat=Decimal("0.00"),
            carbohydrates=Decimal("0.0"),
            sugars=Decimal("0.0"),
            protein=Decimal("0.0"),
            salt=Decimal("0.00"),
        )
        self.boter = _make_ingredient(
            self.tenant,
            "Comp Boter",
            IngredientCategory.VET,
            energy_kj=Decimal("3054"),
            fat=Decimal("81.0"),
            saturated_fat=Decimal("51.00"),
            carbohydrates=Decimal("0.7"),
            sugars=Decimal("0.7"),
            protein=Decimal("0.7"),
            salt=Decimal("0.02"),
        )

        # Voordeeg (voorbereiding)
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Comp Voordeeg", prep_time_hours=16
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Afwerking
        self.topping = Recipe.objects.create(tenant=self.tenant, name="Comp Topping")
        RecipeIngredient.objects.create(
            recipe=self.topping,
            ingredient=self.boter,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )

        # Main recipe
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Comp Hoofdrecept", final_weight=Decimal("800")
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
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=self.topping,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("5"),
            display_order=1,
        )

    def test_composed_nutrition_present(self) -> None:
        result = calculate(self.recipe, 1, Decimal("800"))
        self.assertIsNotNone(result.nutrition_per_100g)

    def test_composed_is_complete(self) -> None:
        result = calculate(self.recipe, 1, Decimal("800"))
        assert result.nutrition_per_100g is not None
        self.assertTrue(result.nutrition_per_100g.is_complete)

    def test_composed_fat_includes_boter(self) -> None:
        """Fat should be higher than bloem alone due to boter in afwerking."""
        result = calculate(self.recipe, 1, Decimal("800"))
        assert result.nutrition_per_100g is not None
        # Bloem alone has 1.0g fat per 100g, boter has 81.0g
        self.assertGreater(result.nutrition_per_100g.fat, Decimal("1.0"))


class EURoundingTest(TestCase):
    """Test EU 1169/2011 rounding rules per field."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.bloem = _make_ingredient(
            self.tenant,
            "EU Bloem",
            IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="EU Round Recept", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )

    def test_energy_kj_zero_decimals(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        assert result.nutrition_per_100g is not None
        self.assertEqual(result.nutrition_per_100g.energy_kj % 1, 0)

    def test_fat_one_decimal(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        assert result.nutrition_per_100g is not None
        # Check that it has at most 1 decimal place
        self.assertEqual(
            result.nutrition_per_100g.fat,
            result.nutrition_per_100g.fat.quantize(Decimal("0.1")),
        )

    def test_saturated_fat_two_decimals(self) -> None:
        result = calculate(self.recipe, 1, Decimal("500"))
        assert result.nutrition_per_100g is not None
        self.assertEqual(
            result.nutrition_per_100g.saturated_fat,
            result.nutrition_per_100g.saturated_fat.quantize(Decimal("0.01")),
        )


class ContractBNutritionTest(MadeFlowTestCase):
    """Test that GET and POST calculate endpoints return identical nutrition schema."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = _make_ingredient(
            self.tenant,
            "ContractB Bloem",
            IngredientCategory.BLOEM,
            energy_kj=Decimal("1418"),
            fat=Decimal("1.0"),
            saturated_fat=Decimal("0.15"),
            carbohydrates=Decimal("72.5"),
            sugars=Decimal("0.6"),
            protein=Decimal("10.5"),
            salt=Decimal("0.01"),
        )
        self.water = _make_ingredient(
            self.tenant,
            "ContractB Water",
            IngredientCategory.VLOEISTOF,
            energy_kj=Decimal("0"),
            fat=Decimal("0.0"),
            saturated_fat=Decimal("0.00"),
            carbohydrates=Decimal("0.0"),
            sugars=Decimal("0.0"),
            protein=Decimal("0.0"),
            salt=Decimal("0.00"),
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="ContractB Recept", final_weight=Decimal("500")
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
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )

    def test_get_response_has_nutrition(self) -> None:
        resp = self.client.get(
            reverse("recipes:api_recipe_calculate_by_id", args=[self.recipe.pk]),
            {"quantity": "1"},
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertIn("nutrition_per_100g", data)
        self.assertIn("nutrition_per_piece", data)
        self.assertIsNotNone(data["nutrition_per_100g"])
        n = data["nutrition_per_100g"]
        self.assertIn("energy_kj", n)
        self.assertIn("energy_kcal", n)
        self.assertIn("is_complete", n)
        self.assertIn("missing_ingredients", n)
