"""
Tests for recipes models.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError
from django.test import TestCase

from core.models import Tenant
from recipes.constants import ComponentRole, IngredientCategory, InputMode
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient


class IngredientModelTests(TestCase):
    """Tests for the Ingredient model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_create_ingredient(self) -> None:
        """Test creating an ingredient with all fields."""
        ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Tarwebloem Custom",
            category=IngredientCategory.BLOEM,
            unit="kg",
            cost_per_kg=Decimal("1.50"),
            allergens=["gluten"],
            sort_order=1,
            is_active=True,
        )
        self.assertEqual(ingredient.name, "Test Tarwebloem Custom")
        self.assertEqual(ingredient.category, IngredientCategory.BLOEM)
        self.assertEqual(ingredient.cost_per_kg, Decimal("1.50"))
        self.assertEqual(ingredient.allergens, ["gluten"])
        self.assertTrue(ingredient.is_active)
        self.assertIsNotNone(ingredient.created_at)
        self.assertIsNotNone(ingredient.updated_at)

    def test_ingredient_str(self) -> None:
        """Test __str__ returns the ingredient name."""
        ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Roggemeel Custom",
            category=IngredientCategory.BLOEM,
        )
        self.assertEqual(str(ingredient), "Test Roggemeel Custom")

    def test_ingredient_unique_per_tenant(self) -> None:
        """Test that the same ingredient name + tenant raises IntegrityError."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Zout Custom",
            category=IngredientCategory.ZOUT,
        )
        with self.assertRaises(IntegrityError):
            Ingredient.objects.create(
                tenant=self.tenant,
                name="Test Zout Custom",
                category=IngredientCategory.ZOUT,
            )

    def test_ingredient_same_name_different_tenant(self) -> None:
        """Test that ingredient can be created (single tenant system)."""
        # Since Tenant is singleton, we test that we can create ingredients
        ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Water Custom",
            category=IngredientCategory.VLOEISTOF,
        )
        self.assertEqual(ingredient.name, "Test Water Custom")
        self.assertEqual(ingredient.tenant, self.tenant)


class RecipeModelTests(TestCase):
    """Tests for the Recipe model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_create_recipe(self) -> None:
        """Test creating a recipe."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Speltbrood",
            final_weight=Decimal("897"),
            production_loss=Decimal("5.0"),
            bake_loss=Decimal("10.0"),
            notes="Een heerlijk speltbrood",
        )
        self.assertEqual(recipe.name, "Test Speltbrood")
        self.assertEqual(recipe.final_weight, Decimal("897"))
        self.assertEqual(recipe.production_loss, Decimal("5.0"))
        self.assertEqual(recipe.bake_loss, Decimal("10.0"))
        self.assertTrue(recipe.is_active)

    def test_recipe_str(self) -> None:
        """Test __str__ returns the recipe name."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Pain aux Germe",
        )
        self.assertEqual(str(recipe), "Pain aux Germe")

    def test_recipe_default_category(self) -> None:
        """Test that new recipes default to no category (None)."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Default Category",
        )
        self.assertIsNone(recipe.category)

    def test_recipe_category_fk(self) -> None:
        """Test creating a recipe with a RecipeCategory FK."""
        cat = RecipeCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
        )
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Brood Category",
            category=cat,
        )
        self.assertEqual(recipe.category, cat)
        assert recipe.category is not None
        self.assertEqual(recipe.category.name, "Brood")

    def test_recipe_category_set_null(self) -> None:
        """Test that deleting a category sets recipe.category to None."""
        cat = RecipeCategory.objects.create(
            tenant=self.tenant,
            name="Tijdelijk",
        )
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test SET_NULL",
            category=cat,
        )
        cat.delete()
        recipe.refresh_from_db()
        self.assertIsNone(recipe.category)

    def test_recipe_prep_time(self) -> None:
        """Test prep_time_hours field on Recipe."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg Recipe",
            prep_time_hours=16,
        )
        self.assertEqual(recipe.prep_time_hours, 16)

        # Test null value
        recipe_no_prep = Recipe.objects.create(
            tenant=self.tenant,
            name="No Prep Recipe",
        )
        self.assertIsNone(recipe_no_prep.prep_time_hours)


class RecipeIngredientModelTests(TestCase):
    """Tests for the RecipeIngredient model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test Recipe",
        )
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Bloem Ingredient",
            category=IngredientCategory.BLOEM,
        )

    def test_create_recipe_ingredient(self) -> None:
        """Test creating a recipe ingredient with percentage."""
        recipe_ingredient = RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ingredient,
            percentage=Decimal("100.00"),
            input_mode=InputMode.PCT,
            is_flour=True,
        )
        self.assertEqual(recipe_ingredient.percentage, Decimal("100.00"))
        self.assertEqual(recipe_ingredient.input_mode, InputMode.PCT)
        self.assertTrue(recipe_ingredient.is_flour)
        self.assertIsNone(recipe_ingredient.amount_grams)

    def test_create_recipe_ingredient_grams(self) -> None:
        """Test creating a recipe ingredient with grams."""
        water = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Water Ingredient",
            category=IngredientCategory.VLOEISTOF,
        )
        recipe_ingredient = RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            amount_grams=Decimal("500.00"),
            input_mode=InputMode.GRAM,
        )
        self.assertEqual(recipe_ingredient.amount_grams, Decimal("500.00"))
        self.assertEqual(recipe_ingredient.input_mode, InputMode.GRAM)
        self.assertIsNone(recipe_ingredient.percentage)
        self.assertFalse(recipe_ingredient.is_flour)

    def test_recipe_ingredient_ordering(self) -> None:
        """Test that recipe ingredients are ordered by display_order."""
        water = Ingredient.objects.create(
            tenant=self.tenant,
            name="Test Water For Order",
            category=IngredientCategory.VLOEISTOF,
        )
        ing2 = RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("65.0"),
            display_order=1,
        )
        ing1 = RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ingredient,
            percentage=Decimal("100.0"),
            display_order=0,
        )
        ingredients = list(self.recipe.recipe_ingredients.all())
        self.assertEqual(ingredients[0], ing1)
        self.assertEqual(ingredients[1], ing2)

    def test_recipe_ingredient_allows_duplicate(self) -> None:
        """Test that same ingredient can appear multiple times in a recipe."""
        # Same ingredient twice is allowed (e.g., water in different steps)
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ingredient,
            percentage=Decimal("50.00"),
            display_order=0,
        )
        # Should not raise IntegrityError
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.ingredient,
            percentage=Decimal("25.00"),
            display_order=1,
        )
        self.assertEqual(self.recipe.recipe_ingredients.count(), 2)


class RecipeCompositionModelTests(TestCase):
    """Tests for the RecipeComposition model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.parent_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Parent Bread",
        )
        self.child_recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg Component",
            prep_time_hours=16,
        )

    def test_create_composition(self) -> None:
        """Test creating a recipe composition with parent + child + role."""
        composition = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )
        self.assertEqual(composition.parent_recipe, self.parent_recipe)
        self.assertEqual(composition.child_recipe, self.child_recipe)
        self.assertEqual(composition.role, ComponentRole.VOORBEREIDING)

    def test_composition_unique(self) -> None:
        """Test that same child cannot appear twice in parent."""
        RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        with self.assertRaises(IntegrityError):
            RecipeComposition.objects.create(
                parent_recipe=self.parent_recipe,
                child_recipe=self.child_recipe,
                role=ComponentRole.OVERIG,  # Different role, same child
            )

    def test_composition_protect_child(self) -> None:
        """Test that child recipe cannot be deleted when in use."""
        RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        from django.db.models import ProtectedError

        with self.assertRaises(ProtectedError):
            self.child_recipe.delete()

    def test_composition_cascade_parent(self) -> None:
        """Test that deleting parent removes compositions."""
        composition = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        composition_id = composition.id
        self.parent_recipe.delete()
        self.assertFalse(RecipeComposition.objects.filter(id=composition_id).exists())
        # Child recipe should still exist
        self.assertTrue(Recipe.objects.filter(id=self.child_recipe.id).exists())

    def test_recipe_used_in(self) -> None:
        """Test that child_recipe.used_in shows all parents."""
        parent2 = Recipe.objects.create(
            tenant=self.tenant,
            name="Another Parent",
        )
        RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        RecipeComposition.objects.create(
            parent_recipe=parent2,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        used_in = list(self.child_recipe.used_in.all())
        self.assertEqual(len(used_in), 2)
        parent_ids = [comp.parent_recipe.id for comp in used_in]
        self.assertIn(self.parent_recipe.id, parent_ids)
        self.assertIn(parent2.id, parent_ids)

    def test_composition_ordering(self) -> None:
        """Test that compositions are ordered by display_order."""
        child2 = Recipe.objects.create(
            tenant=self.tenant,
            name="Afwerking Component",
        )
        comp2 = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=child2,
            role=ComponentRole.AFWERKING,
            display_order=1,
        )
        comp1 = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )
        components = list(self.parent_recipe.components.all())
        self.assertEqual(components[0], comp1)
        self.assertEqual(components[1], comp2)

    def test_composition_is_main_dough_ingredient_default(self) -> None:
        """Test that is_main_dough_ingredient defaults to False."""
        composition = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
        )
        self.assertFalse(composition.is_main_dough_ingredient)

    def test_composition_is_main_dough_ingredient_true(self) -> None:
        """Test setting is_main_dough_ingredient to True."""
        composition = RecipeComposition.objects.create(
            parent_recipe=self.parent_recipe,
            child_recipe=self.child_recipe,
            role=ComponentRole.VOORBEREIDING,
            is_main_dough_ingredient=True,
        )
        self.assertTrue(composition.is_main_dough_ingredient)

    def test_no_hoofddeeg_role(self) -> None:
        """Test that 'hoofddeeg' is not in ComponentRole choices."""
        role_values = [choice[0] for choice in ComponentRole.CHOICES]
        self.assertNotIn("hoofddeeg", role_values)
        self.assertIn("voorbereiding", role_values)
        self.assertIn("afwerking", role_values)
        self.assertIn("basisdeeg", role_values)
        self.assertIn("overig", role_values)
