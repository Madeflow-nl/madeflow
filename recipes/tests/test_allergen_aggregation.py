"""
Tests for allergen aggregation and ingredient declaration services.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.models import (
    Ingredient,
    Recipe,
    RecipeIngredient,
)
from recipes.services.recipe_calc import (
    aggregate_recipe_allergens,
    generate_ingredient_declaration,
)
from recipes.tests.stuk_van_het_recept import per_stuk


class AggregateRecipeAllergensTests(TestCase):
    """Tests for aggregate_recipe_allergens."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.tarwebloem.allergens = ["gluten"]
        self.tarwebloem.save()

        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.water.allergens = []
        self.water.save()

    def test_simple_recipe_aggregation(self) -> None:
        """Simple recipe returns allergens from its ingredients."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Aggregation",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        result = aggregate_recipe_allergens(recipe)

        codes = [a["code"] for a in result["allergens"]]
        self.assertIn("gluten", codes)

        gluten = next(a for a in result["allergens"] if a["code"] == "gluten")
        self.assertIn("Tarwebloem", gluten["sources"])

        self.assertIn("Water / H2O", result["missing"])

    def test_composed_recipe_aggregation(self) -> None:
        """Composed recipe aggregates allergens from all components."""
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")

        roggemeel = Ingredient.objects.get(tenant=self.tenant, name="Roggemeel")
        roggemeel.allergens = ["gluten"]
        roggemeel.save()

        result = aggregate_recipe_allergens(liberte)

        codes = [a["code"] for a in result["allergens"]]
        self.assertIn("gluten", codes)

        gluten = next(a for a in result["allergens"] if a["code"] == "gluten")
        self.assertIn("Roggemeel", gluten["sources"])

    def test_multiple_allergens(self) -> None:
        """Recipe with multiple allergen types aggregates correctly."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Multi Allergen",
            final_weight=Decimal("500"),
        )
        boter = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestBoter",
            category="vet",
            allergens=["milk"],
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=boter,
            percentage=Decimal("10"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        result = aggregate_recipe_allergens(recipe)
        codes = [a["code"] for a in result["allergens"]]
        self.assertIn("gluten", codes)
        self.assertIn("milk", codes)

    def test_no_allergens(self) -> None:
        """Recipe with no allergens returns empty list."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="No Allergens",
            final_weight=Decimal("500"),
        )
        zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        zout.allergens = []
        zout.save()

        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        result = aggregate_recipe_allergens(recipe)
        self.assertEqual(result["allergens"], [])
        self.assertEqual(len(result["missing"]), 2)

    def test_allergens_sorted_by_code(self) -> None:
        """Allergens should be sorted alphabetically by code."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Sorted Test",
            final_weight=Decimal("500"),
        )
        ing_soy = Ingredient.objects.create(
            tenant=self.tenant,
            name="SojaLecithine",
            category="overig",
            allergens=["soy"],
        )
        ing_eggs = Ingredient.objects.create(
            tenant=self.tenant,
            name="TestEieren",
            category="overig",
            allergens=["eggs"],
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ing_soy,
            percentage=Decimal("1"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ing_eggs,
            percentage=Decimal("5"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        result = aggregate_recipe_allergens(recipe)
        codes = [a["code"] for a in result["allergens"]]
        self.assertEqual(codes, sorted(codes))


class GenerateIngredientDeclarationTests(TestCase):
    """Tests for generate_ingredient_declaration."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()

        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.tarwebloem.allergens = ["gluten"]
        self.tarwebloem.save()

        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.water.allergens = []
        self.water.save()

        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.zout.allergens = []
        self.zout.save()

    def test_declaration_sorted_by_weight(self) -> None:
        """Ingredients are sorted by weight, heaviest first."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Declaration Sort Test",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )

        calc_result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        declaration = generate_ingredient_declaration(recipe, calc_result)

        tarwe_pos = declaration.lower().find("tarwebloem")
        water_pos = declaration.lower().find("water")
        zout_pos = declaration.lower().find("zout")
        self.assertLess(tarwe_pos, water_pos)
        self.assertLess(water_pos, zout_pos)

    def test_allergens_in_uppercase_bold(self) -> None:
        """Allergenic ingredients should be in UPPERCASE within <strong> tags."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Declaration Bold Test",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        calc_result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        declaration = generate_ingredient_declaration(recipe, calc_result)

        self.assertIn("<strong>TARWEBLOEM</strong>", declaration)
        self.assertNotIn("<strong>WATER", declaration)
        self.assertIn("water", declaration)

    def test_non_allergen_lowercase(self) -> None:
        """Non-allergenic ingredients should be in lowercase."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Lowercase Test",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.zout,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )

        calc_result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        declaration = generate_ingredient_declaration(recipe, calc_result)
        self.assertIn("zout", declaration)
        self.assertNotIn("ZOUT", declaration)

    def test_declaration_comma_separated(self) -> None:
        """Ingredients should be comma-separated."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Comma Test",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        calc_result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        declaration = generate_ingredient_declaration(recipe, calc_result)
        self.assertIn(", ", declaration)

    def test_single_ingredient_declaration(self) -> None:
        """Recipe with one ingredient returns that ingredient."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Single Declaration",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=False,
            display_order=0,
        )

        calc_result = per_stuk(
            recipe=recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        declaration = generate_ingredient_declaration(recipe, calc_result)
        self.assertIn("water", declaration)
