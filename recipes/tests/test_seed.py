"""
Tests for seed ingredients, category guesser, and seed recipes.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.constants import (
    SEED_INGREDIENTS,
    IngredientCategory,
    guess_category,
    seed_recipe_categories,
)
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient


class GuessCategoryTests(TestCase):
    """Tests for the guess_category function."""

    def test_guess_category_bloem(self) -> None:
        """Test guessing bloem category."""
        self.assertEqual(guess_category("Tarwebloem"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Speltmeel"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Volkorenmeel"), IngredientCategory.BLOEM)

    def test_guess_category_vloeistof(self) -> None:
        """Test guessing vloeistof category."""
        self.assertEqual(guess_category("Water"), IngredientCategory.VLOEISTOF)
        self.assertEqual(guess_category("H2O"), IngredientCategory.VLOEISTOF)
        self.assertEqual(guess_category("Karnemelk"), IngredientCategory.VLOEISTOF)

    def test_guess_category_desem(self) -> None:
        """Test guessing gist_desem category."""
        self.assertEqual(guess_category("Speltdesem"), IngredientCategory.GIST_DESEM)
        self.assertEqual(guess_category("Bakkersgist"), IngredientCategory.GIST_DESEM)

    def test_guess_category_vet(self) -> None:
        """Test guessing vet category."""
        self.assertEqual(guess_category("Boter"), IngredientCategory.VET)
        self.assertEqual(guess_category("Olijfolie"), IngredientCategory.VET)

    def test_guess_category_zout(self) -> None:
        """Test guessing zout category."""
        self.assertEqual(guess_category("Zout"), IngredientCategory.ZOUT)

    def test_guess_category_overig(self) -> None:
        """Test guessing overig category for unknown ingredients."""
        self.assertEqual(guess_category("Rozijnen"), IngredientCategory.OVERIG)
        self.assertEqual(guess_category("Suiker"), IngredientCategory.OVERIG)

    def test_guess_category_case_insensitive(self) -> None:
        """Test that category guessing is case-insensitive."""
        self.assertEqual(guess_category("TARWEBLOEM"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("water"), IngredientCategory.VLOEISTOF)
        self.assertEqual(guess_category("BOTER"), IngredientCategory.VET)


class SeedIngredientsTests(TestCase):
    """Tests for seed ingredients functionality."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_seed_creates_ingredients(self) -> None:
        """Test that seed migration creates base ingredients per tenant."""
        count = Ingredient.objects.filter(tenant=self.tenant).count()
        # Migration creates 19 base + Roggedesem-starter = 20
        self.assertGreaterEqual(count, 19)

    def test_seed_idempotent(self) -> None:
        """Test that running seed logic twice doesn't create duplicates."""
        # First run: ensure all seed ingredients exist
        for name, category, allergens in SEED_INGREDIENTS:
            Ingredient.objects.get_or_create(
                tenant=self.tenant,
                name=name,
                defaults={"category": category, "allergens": allergens},
            )
        initial_count = Ingredient.objects.filter(tenant=self.tenant).count()

        # Second run: should not create duplicates
        for name, category, allergens in SEED_INGREDIENTS:
            Ingredient.objects.get_or_create(
                tenant=self.tenant,
                name=name,
                defaults={"category": category, "allergens": allergens},
            )

        final_count = Ingredient.objects.filter(tenant=self.tenant).count()
        self.assertEqual(initial_count, final_count)


class SeedRecipesTests(TestCase):
    """Tests for seed recipes functionality."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_seed_data_creates_recipes(self) -> None:
        """Test that seed migration creates 4 recipes: Liberté, Roggedesem, Liberté Hoofddeeg, Focaccia."""
        recipes = Recipe.objects.filter(tenant=self.tenant)
        recipe_names = set(recipes.values_list("name", flat=True))

        self.assertIn("Liberté", recipe_names)
        self.assertIn("Roggedesem", recipe_names)
        self.assertIn("Liberté Hoofddeeg", recipe_names)
        self.assertIn("Focaccia", recipe_names)
        self.assertEqual(recipes.count(), 4)

    def test_seed_liberte_has_composition(self) -> None:
        """Test that Liberté has 2 components via RecipeComposition."""
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")
        components = RecipeComposition.objects.filter(parent_recipe=liberte)

        self.assertEqual(components.count(), 2)

        # Check roles (hoofddeeg was migrated to overig)
        roles = set(components.values_list("role", flat=True))
        self.assertEqual(roles, {"voorbereiding", "overig"})

    def test_seed_roggedesem_used_in_liberte(self) -> None:
        """Test that Roggedesem.used_in contains Liberté."""
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")

        # used_in is the related_name for child_recipe FK
        used_in = RecipeComposition.objects.filter(child_recipe=roggedesem)
        parent_recipes = [comp.parent_recipe for comp in used_in]

        self.assertIn(liberte, parent_recipes)

    def test_seed_focaccia_no_composition(self) -> None:
        """Test that Focaccia has 0 components and 5 ingredients."""
        focaccia = Recipe.objects.get(tenant=self.tenant, name="Focaccia")

        # No composition
        components = RecipeComposition.objects.filter(parent_recipe=focaccia)
        self.assertEqual(components.count(), 0)

        # 5 ingredients
        ingredients = RecipeIngredient.objects.filter(recipe=focaccia)
        self.assertEqual(ingredients.count(), 5)

    def test_seed_roggedesem_has_prep_time(self) -> None:
        """Test that Roggedesem has prep_time_hours set."""
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")
        self.assertEqual(roggedesem.prep_time_hours, 16)

    def test_seed_liberte_has_final_weight(self) -> None:
        """Test that Liberté has final_weight set. Loss fields fall back to tenant defaults."""
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")
        # 780 g uit de seed; migratie 0056 (verlies als percentage van het deeg) zet het stuk
        # naar rato van de factoren bij de standaard 5 % + 10 %: 780 x 1,05 x 1,10 x 0,95 x 0,90.
        self.assertEqual(liberte.final_weight, Decimal("770.27"))
        # production_loss and bake_loss are None (uses tenant defaults)
        self.assertIsNone(liberte.production_loss)
        self.assertIsNone(liberte.bake_loss)

    def test_seed_roggedesem_is_main_dough_ingredient(self) -> None:
        """Test that Roggedesem composition has is_main_dough_ingredient=True."""
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")

        composition = RecipeComposition.objects.get(
            parent_recipe=liberte,
            child_recipe=roggedesem,
        )

        self.assertTrue(composition.is_main_dough_ingredient)


class SeedRecipeCategoriesTests(TestCase):
    """Tests for seed_recipe_categories function."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_creates_six_categories(self) -> None:
        """Test that seed_recipe_categories creates 6 default categories."""
        seed_recipe_categories(self.tenant)
        categories = RecipeCategory.objects.filter(tenant=self.tenant)
        self.assertEqual(categories.count(), 6)
        names = set(categories.values_list("name", flat=True))
        self.assertEqual(names, {"Brood", "Gebak", "Zoet", "Voordeeg", "Afwerking", "Overig"})

    def test_idempotent(self) -> None:
        """Test that calling seed_recipe_categories twice doesn't create duplicates."""
        seed_recipe_categories(self.tenant)
        seed_recipe_categories(self.tenant)
        categories = RecipeCategory.objects.filter(tenant=self.tenant)
        self.assertEqual(categories.count(), 6)
