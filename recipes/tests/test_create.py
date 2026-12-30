"""
Tests for recipe creation service.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.constants import IngredientCategory
from recipes.models import Ingredient
from recipes.services.recipe_create import (
    CircularReferenceError,
    ComponentInput,
    IngredientInput,
    NewRecipeData,
    create_composed_recipe,
    create_recipe,
    get_recipe_usage,
)


class CreateRecipeTests(TestCase):
    """Tests for create_recipe function."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_create_simple_recipe(self) -> None:
        """Test creating a simple recipe with 4 ingredients."""
        ingredients = [
            IngredientInput(
                ingredient_name="Tarwebloem",
                percentage=Decimal("100"),
                input_mode="pct",
                display_order=0,
            ),
            IngredientInput(
                ingredient_name="Water / H2O",
                percentage=Decimal("65"),
                input_mode="pct",
                display_order=1,
            ),
            IngredientInput(
                ingredient_name="Zout",
                percentage=Decimal("2"),
                input_mode="pct",
                display_order=2,
            ),
            IngredientInput(
                ingredient_name="Bakkersgist",
                percentage=Decimal("1"),
                input_mode="pct",
                display_order=3,
            ),
        ]

        recipe = create_recipe(
            tenant=self.tenant,
            name="Test Brood",
            ingredients=ingredients,
            final_weight=Decimal("500"),
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )

        self.assertEqual(recipe.name, "Test Brood")
        self.assertEqual(recipe.final_weight, Decimal("500"))
        self.assertEqual(recipe.production_loss, Decimal("5"))
        self.assertEqual(recipe.bake_loss, Decimal("10"))
        self.assertEqual(recipe.recipe_ingredients.count(), 4)

        # Verify ingredient order
        ing_names = list(
            recipe.recipe_ingredients.order_by("display_order").values_list(
                "ingredient__name", flat=True
            )
        )
        self.assertEqual(ing_names, ["Tarwebloem", "Water / H2O", "Zout", "Bakkersgist"])

    def test_create_recipe_with_prep_time(self) -> None:
        """Test creating a recipe with 16 hours prep time."""
        ingredients = [
            IngredientInput(
                ingredient_name="Roggemeel",
                percentage=Decimal("100"),
                input_mode="pct",
            ),
            IngredientInput(
                ingredient_name="Water / H2O",
                percentage=Decimal("100"),
                input_mode="pct",
            ),
        ]

        recipe = create_recipe(
            tenant=self.tenant,
            name="Test Voordeeg PrepTime",
            ingredients=ingredients,
            prep_time_hours=16,
        )

        self.assertEqual(recipe.name, "Test Voordeeg PrepTime")
        self.assertEqual(recipe.prep_time_hours, 16)

    def test_create_updates_last_used_at(self) -> None:
        """Test that last_used_at is updated on used ingredients."""
        # Get existing ingredient
        ingredient = Ingredient.objects.filter(tenant=self.tenant).first()
        self.assertIsNotNone(ingredient)
        assert ingredient is not None

        old_last_used = ingredient.last_used_at

        ingredients = [
            IngredientInput(
                ingredient_name=ingredient.name,
                percentage=Decimal("100"),
                input_mode="pct",
                # Meel: een deeg met percentages zonder meel weigert aanmaken (productowner 9 dec "1a").
                is_flour=True,
            ),
        ]

        create_recipe(
            tenant=self.tenant,
            name="Test Recipe LU",
            ingredients=ingredients,
        )

        ingredient.refresh_from_db()
        self.assertIsNotNone(ingredient.last_used_at)
        assert ingredient.last_used_at is not None
        if old_last_used is not None:
            self.assertGreater(ingredient.last_used_at, old_last_used)

    def test_empty_rows_ignored(self) -> None:
        """Test that ingredients with empty names are ignored."""
        ingredients = [
            IngredientInput(
                ingredient_name="Tarwebloem",
                percentage=Decimal("100"),
                input_mode="pct",
            ),
            IngredientInput(
                ingredient_name="",
                percentage=Decimal("50"),
                input_mode="pct",
            ),
            IngredientInput(
                ingredient_name="   ",
                percentage=Decimal("25"),
                input_mode="pct",
            ),
        ]

        recipe = create_recipe(
            tenant=self.tenant,
            name="Test Empty Rows",
            ingredients=ingredients,
        )

        self.assertEqual(recipe.recipe_ingredients.count(), 1)

    def test_no_percentage_no_amount_ignored(self) -> None:
        """Test that ingredients with no percentage and no amount are ignored."""
        ingredients = [
            IngredientInput(
                ingredient_name="Tarwebloem",
                percentage=Decimal("100"),
            ),
            IngredientInput(
                ingredient_name="Water / H2O",
                percentage=None,
                amount_grams=None,
            ),
        ]

        recipe = create_recipe(
            tenant=self.tenant,
            name="Test No Values",
            ingredients=ingredients,
        )

        self.assertEqual(recipe.recipe_ingredients.count(), 1)

    def test_new_ingredient_created(self) -> None:
        """Test that new ingredients are created with guessed category."""
        # Verify ingredient doesn't exist
        self.assertFalse(Ingredient.objects.filter(tenant=self.tenant, name="Kamutmeel").exists())

        ingredients = [
            IngredientInput(
                ingredient_name="Kamutmeel",
                percentage=Decimal("100"),
                input_mode="pct",
            ),
        ]

        create_recipe(
            tenant=self.tenant,
            name="Test New Ingredient",
            ingredients=ingredients,
        )

        # Verify ingredient was created with correct category
        ingredient = Ingredient.objects.get(tenant=self.tenant, name="Kamutmeel")
        self.assertEqual(ingredient.category, IngredientCategory.BLOEM)

    def test_is_flour_set_from_category(self) -> None:
        """Test that is_flour is set based on ingredient category."""
        ingredients = [
            IngredientInput(
                ingredient_name="Tarwebloem",
                percentage=Decimal("100"),
            ),
            IngredientInput(
                ingredient_name="Water / H2O",
                percentage=Decimal("65"),
            ),
        ]

        recipe = create_recipe(
            tenant=self.tenant,
            name="Test Is Flour",
            ingredients=ingredients,
        )

        flour_ing = recipe.recipe_ingredients.filter(ingredient__name="Tarwebloem").first()
        water_ing = recipe.recipe_ingredients.filter(ingredient__name="Water / H2O").first()

        self.assertIsNotNone(flour_ing)
        self.assertIsNotNone(water_ing)
        assert flour_ing is not None
        assert water_ing is not None

        self.assertTrue(flour_ing.is_flour)
        self.assertFalse(water_ing.is_flour)


class CreateComposedRecipeTests(TestCase):
    """Tests for create_composed_recipe function."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_create_composed_recipe(self) -> None:
        """Test creating Liberté with 2 existing components."""
        # First create component recipes
        roggedesem = create_recipe(
            tenant=self.tenant,
            name="Roggedesem Component",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    percentage=Decimal("100"),
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("100"),
                ),
            ],
            prep_time_hours=16,
        )

        hoofddeeg = create_recipe(
            tenant=self.tenant,
            name="Hoofddeeg Component",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("65"),
                ),
            ],
        )

        # Create composed recipe
        components = [
            ComponentInput(
                child_recipe_id=roggedesem.id,
                role="voorbereiding",
                display_order=0,
            ),
            ComponentInput(
                child_recipe_id=hoofddeeg.id,
                role="overig",
                display_order=1,
            ),
        ]

        liberte = create_composed_recipe(
            tenant=self.tenant,
            name="Liberté Test Composed",
            components=components,
            final_weight=Decimal("750"),
        )

        self.assertEqual(liberte.name, "Liberté Test Composed")
        self.assertEqual(liberte.components.count(), 2)
        self.assertEqual(liberte.recipe_ingredients.count(), 0)

        # Verify component roles and order
        comp_list = list(
            liberte.components.order_by("display_order").values_list("child_recipe__name", "role")
        )
        self.assertEqual(
            comp_list,
            [
                ("Roggedesem Component", "voorbereiding"),
                ("Hoofddeeg Component", "overig"),
            ],
        )

    def test_create_composed_with_new_child(self) -> None:
        """Test creating composed recipe with inline new child recipe."""
        components = [
            ComponentInput(
                new_recipe_data=NewRecipeData(
                    name="Inline Voordeeg",
                    ingredients=[
                        IngredientInput(
                            ingredient_name="Tarwebloem",
                            percentage=Decimal("100"),
                        ),
                        IngredientInput(
                            ingredient_name="Water / H2O",
                            percentage=Decimal("50"),
                        ),
                    ],
                    prep_time_hours=12,
                ),
                role="voorbereiding",
                display_order=0,
            ),
        ]

        recipe = create_composed_recipe(
            tenant=self.tenant,
            name="Recipe With Inline Child",
            components=components,
        )

        self.assertEqual(recipe.components.count(), 1)

        # Verify child recipe was created
        child = recipe.components.first()
        self.assertIsNotNone(child)
        assert child is not None
        self.assertEqual(child.child_recipe.name, "Inline Voordeeg")
        self.assertEqual(child.child_recipe.prep_time_hours, 12)
        self.assertEqual(child.child_recipe.recipe_ingredients.count(), 2)

    def test_circular_reference_prevented(self) -> None:
        """Test that A contains B contains A raises error."""
        from recipes.services.recipe_create import validate_no_circular_ref

        # Create recipe A
        recipe_a = create_recipe(
            tenant=self.tenant,
            name="Recipe A",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create recipe B containing A
        recipe_b = create_composed_recipe(
            tenant=self.tenant,
            name="Recipe B",
            components=[
                ComponentInput(
                    child_recipe_id=recipe_a.id,
                    role="overig",
                ),
            ],
        )

        # Try to add B to A - should fail (B already contains A)
        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(recipe_a.id, recipe_b.id, self.tenant)

    def test_circular_reference_self(self) -> None:
        """Test that adding a recipe as its own component raises error."""
        from recipes.services.recipe_create import validate_no_circular_ref

        recipe = create_recipe(
            tenant=self.tenant,
            name="Self Reference",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Test that validate_no_circular_ref catches self-reference
        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(recipe.id, recipe.id, self.tenant)


class GetRecipeUsageTests(TestCase):
    """Tests for get_recipe_usage function."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()

    def test_get_recipe_usage(self) -> None:
        """Test that Roggedesem used_in returns Liberté."""
        # Create roggedesem
        roggedesem = create_recipe(
            tenant=self.tenant,
            name="Roggedesem Usage Test",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Initially no usage
        self.assertEqual(get_recipe_usage(roggedesem), [])

        # Create Liberté using roggedesem
        create_composed_recipe(
            tenant=self.tenant,
            name="Liberté Usage Test",
            components=[
                ComponentInput(
                    child_recipe_id=roggedesem.id,
                    role="voorbereiding",
                ),
            ],
        )

        # Now roggedesem is used in Liberté
        usage = get_recipe_usage(roggedesem)
        self.assertEqual(usage, ["Liberté Usage Test"])

    def test_get_recipe_usage_multiple(self) -> None:
        """Test recipe used in multiple parents."""
        # Create shared component
        shared = create_recipe(
            tenant=self.tenant,
            name="Shared Component",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create two parent recipes using it
        create_composed_recipe(
            tenant=self.tenant,
            name="Parent A",
            components=[ComponentInput(child_recipe_id=shared.id)],
        )
        create_composed_recipe(
            tenant=self.tenant,
            name="Parent B",
            components=[ComponentInput(child_recipe_id=shared.id)],
        )

        usage = get_recipe_usage(shared)
        self.assertEqual(sorted(usage), ["Parent A", "Parent B"])
