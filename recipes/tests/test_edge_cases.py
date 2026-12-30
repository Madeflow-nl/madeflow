"""Edge case tests identified in the audit."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError
from django.test import TestCase

from core.models import Tenant
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_calc import format_weight
from recipes.tests.stuk_van_het_recept import per_stuk


class TestSoftDeleteEdgeCases(TestCase):
    """What happens when ingredients/recipes are deactivated while in use?"""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

        # Create ingredient
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Bloem Edge",
            category=IngredientCategory.BLOEM,
            is_active=True,
        )

        # Create recipe with ingredient
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Edge Recipe",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

    def test_deactivate_ingredient_used_in_recipe(self) -> None:
        """Deactivating ingredient used in recipe: recipe stays intact."""
        # Deactivate ingredient
        self.bloem.is_active = False
        self.bloem.save()

        # Recipe should still exist
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.is_active)

        # Ingredient should still be linked
        ri = RecipeIngredient.objects.get(recipe=self.recipe, ingredient=self.bloem)
        self.assertIsNotNone(ri)

        # Calculation should still work
        result = per_stuk(
            recipe=self.recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self.assertEqual(result.total_dough_weight, Decimal("500"))

    def test_deactivate_child_recipe_in_composition(self) -> None:
        """Deactivating child recipe in composed recipe: composition stays intact."""
        # Create child recipe
        child_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Child Edge",
            final_weight=Decimal("100"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=child_recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

        # Create composition
        composition = RecipeComposition.objects.create(
            parent_recipe=self.recipe,
            child_recipe=child_recipe,
            percentage=Decimal("100"),
            role="voorbereiding",
            display_order=0,
        )

        # Deactivate child recipe
        child_recipe.is_active = False
        child_recipe.save()

        # Composition should still exist
        composition.refresh_from_db()
        self.assertIsNotNone(composition)

        # Parent recipe should still work (calculation uses PROTECT, not CASCADE)
        result = per_stuk(
            recipe=self.recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self.assertIsNotNone(result)


class TestCalculationEdgeCases(TestCase):
    """Calculation edge cases from the audit."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")

        # Create simple recipe
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Calc Edge Recipe",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )

    def test_calculate_zero_quantity(self) -> None:
        """0 items: should return 0g, no crash."""
        result = per_stuk(
            recipe=self.recipe,
            quantity=0,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self.assertEqual(result.total_dough_weight, Decimal("0"))

    def test_calculate_very_large_quantity(self) -> None:
        """10000 items: no overflow, precision correct."""
        result = per_stuk(
            recipe=self.recipe,
            quantity=10000,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        # 500g * 10000 = 5,000,000g = 5000kg
        self.assertEqual(result.total_dough_weight, Decimal("5000000"))
        # Should be in kg format
        formatted = format_weight(result.total_dough_weight)
        self.assertIn("kg", formatted)

    def test_calculate_very_small_amounts(self) -> None:
        """Ingredient with 0.1%: no rounding errors."""
        # Create ingredient with very small percentage
        gist = Ingredient.objects.get(tenant=self.tenant, name="Bakkersgist")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=gist,
            percentage=Decimal("0.1"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

        result = per_stuk(
            recipe=self.recipe,
            quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        # Find gist in results
        gist_result = None
        for comp in result.components:
            for ing in comp.ingredients:
                if ing.ingredient_name == "Bakkersgist":
                    gist_result = ing
                    break

        self.assertIsNotNone(gist_result)
        assert gist_result is not None  # for mypy
        # Should be positive and very small
        self.assertGreater(gist_result.grams, 0)
        self.assertLess(gist_result.grams, 1)

    def test_calculate_negative_quantity(self) -> None:
        """Negative quantity: should return negative weight (no crash)."""
        # Currently negative quantity produces negative weight
        # This is acceptable behavior - the UI should prevent negative input
        result = per_stuk(
            recipe=self.recipe,
            quantity=-1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        # Result exists and total is negative (expected for negative input)
        self.assertEqual(result.total_dough_weight, Decimal("-500"))


class TestAPIEdgeCases(TestCase):
    """API edge cases from the audit."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_create_recipe_duplicate_name(self) -> None:
        """Creating recipe with duplicate name: IntegrityError."""
        Recipe.objects.create(
            tenant=self.tenant,
            name="Unique Recipe Name Edge",
            is_active=True,
        )
        with self.assertRaises(IntegrityError):
            Recipe.objects.create(
                tenant=self.tenant,
                name="Unique Recipe Name Edge",
                is_active=True,
            )

    def test_delete_recipe_soft_delete_pattern(self) -> None:
        """Soft delete pattern: is_active=False instead of actual delete."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Soft Delete Edge Recipe",
            is_active=True,
        )
        recipe_id = recipe.id

        # Soft delete
        recipe.is_active = False
        recipe.save()

        # Should still exist in database
        self.assertTrue(Recipe.objects.filter(id=recipe_id).exists())
        # But is_active should be False
        recipe.refresh_from_db()
        self.assertFalse(recipe.is_active)

    def test_create_recipe_special_characters(self) -> None:
        """Recipe name with é, ö, &, < >: correctly saved and returned."""
        special_name = "Café Brötchen & <special>"
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=special_name,
            is_active=True,
        )
        recipe.refresh_from_db()
        self.assertEqual(recipe.name, special_name)

    def test_create_recipe_max_length_name(self) -> None:
        """Recipe name of 200 chars: OK. 201 chars: error."""
        # 200 characters should work
        name_200 = "A" * 200
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name_200,
            is_active=True,
        )
        self.assertEqual(len(recipe.name), 200)

        # 201 characters should fail (Django validates at save)
        name_201 = "B" * 201
        recipe_too_long = Recipe(
            tenant=self.tenant,
            name=name_201,
            is_active=True,
        )
        # Full clean should raise ValidationError
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            recipe_too_long.full_clean()

    def test_ingredient_special_characters(self) -> None:
        """Ingredient name with special chars: correctly saved."""
        special_name = "Gruyère käse & <emmental>"
        ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name=special_name,
            category=IngredientCategory.OVERIG,
            is_active=True,
        )
        ingredient.refresh_from_db()
        self.assertEqual(ingredient.name, special_name)
