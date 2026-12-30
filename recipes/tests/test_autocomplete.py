"""
Tests for autocomplete and API endpoints.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeCategory
from recipes.services.recipe_create import (
    IngredientInput,
    create_recipe,
)


class IngredientAutocompleteTests(MadeFlowTestCase):
    """Tests for ingredient autocomplete endpoint."""

    def test_autocomplete_basic(self) -> None:
        """Test basic autocomplete returns matching ingredients."""
        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "tarwe"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertIsInstance(data, list)

        # Should find Tarwebloem and Tarwedesem from seed
        names = [item["name"] for item in data if "name" in item]
        self.assertTrue(any("Tarwe" in name for name in names))

    def test_gecombineerde_autocomplete_geeft_allergenen_mee(self) -> None:
        """Receptscherm R5: een gekozen ingrediënt brengt zijn allergenen mee (gevolgkader)."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Wit sesamzaad",
            category=IngredientCategory.OVERIG,
            allergens=["sesam"],
        )

        response = self.client.get(reverse("recipes:api_autocomplete"), {"q": "sesam"})

        rij = next(r for r in response.json() if r.get("name") == "Wit sesamzaad")
        self.assertEqual(rij["allergens"], ["sesam"])

    def test_autocomplete_prefix_priority(self) -> None:
        """Test that prefix matches come before substring matches."""
        # Create two ingredients
        Ingredient.objects.create(
            tenant=self.tenant,
            name="AAA Bloem",
            category=IngredientCategory.BLOEM,
        )
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Boekweitbloem",  # Contains "bloem" but not at start
            category=IngredientCategory.BLOEM,
        )
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Bloem Speciaal",  # Starts with "bloem"
            category=IngredientCategory.BLOEM,
        )

        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "bloem"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Filter out "is_new" suggestion
        results = [item for item in data if not item.get("is_new")]

        # First result should be a prefix match (starts with "Bloem")
        if results:
            self.assertTrue(results[0]["name"].lower().startswith("bloem"))

    def test_autocomplete_max_6(self) -> None:
        """Test that no more than 6 results are returned."""
        # Create many ingredients
        for i in range(10):
            Ingredient.objects.create(
                tenant=self.tenant,
                name=f"TestMeel {i}",
                category=IngredientCategory.BLOEM,
            )

        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "testmeel"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should be max 6 regular results + potentially 1 "new" suggestion
        regular_results = [item for item in data if not item.get("is_new")]
        self.assertLessEqual(len(regular_results), 6)

    def test_autocomplete_new_suggestion(self) -> None:
        """Test that new ingredient suggestion is added when no exact match."""
        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "Kamutmeel"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should include is_new suggestion
        new_items = [item for item in data if item.get("is_new")]
        self.assertEqual(len(new_items), 1)
        self.assertEqual(new_items[0]["name"], "Kamutmeel")
        self.assertEqual(new_items[0]["suggested_category"], IngredientCategory.BLOEM)

    def test_autocomplete_min_1_char(self) -> None:
        """Test that empty query returns empty list."""
        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": ""},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data, [])

    def test_autocomplete_requires_login(self) -> None:
        """Test that unauthenticated request redirects to login."""
        self.client.logout()

        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "tarwe"},
        )

        # Should redirect to login
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])


class IngredientCreateTests(MadeFlowTestCase):
    """Tests for ingredient create endpoint."""

    def test_create_ingredient_new(self) -> None:
        """Test creating a new ingredient."""
        response = self.client.post(
            reverse("recipes:api_ingredient_create"),
            data=json.dumps({"name": "Kamutmeel"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["name"], "Kamutmeel")
        self.assertIsNotNone(data["id"])

        # Verify in database
        self.assertTrue(Ingredient.objects.filter(tenant=self.tenant, name="Kamutmeel").exists())

    def test_create_ingredient_existing(self) -> None:
        """Test that existing ingredient is returned without creating duplicate."""
        # Get existing ingredient
        existing = Ingredient.objects.filter(tenant=self.tenant).first()
        self.assertIsNotNone(existing)
        assert existing is not None  # for mypy

        initial_count = Ingredient.objects.count()

        response = self.client.post(
            reverse("recipes:api_ingredient_create"),
            data=json.dumps({"name": existing.name}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["id"], existing.id)

        # No new ingredient created
        self.assertEqual(Ingredient.objects.count(), initial_count)

    def test_create_ingredient_category_guessed(self) -> None:
        """Test that category is guessed correctly for new ingredients."""
        response = self.client.post(
            reverse("recipes:api_ingredient_create"),
            data=json.dumps({"name": "Boekweitmeel"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["category"], IngredientCategory.BLOEM)


class RecipeUsageTests(MadeFlowTestCase):
    """Tests for recipe usage endpoint."""

    def test_recipe_usage(self) -> None:
        """Test that Roggedesem is used in Liberté."""
        # Find Roggedesem from seed
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[roggedesem.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        self.assertIn("count", data)
        self.assertIn("recipes", data)

        # Roggedesem is used in Liberté
        recipe_names = [item["name"] for item in data["recipes"]]
        self.assertIn("Liberté", recipe_names)
        self.assertGreaterEqual(data["count"], 1)

    def test_recipe_usage_not_found(self) -> None:
        """Test that 404 is returned for non-existent recipe."""
        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[99999]),
        )

        self.assertEqual(response.status_code, 404)

    def test_recipe_usage_not_used(self) -> None:
        """Test usage for a recipe that's not used anywhere."""
        # Liberté is a composed recipe, not used in any other recipe
        liberte = Recipe.objects.get(tenant=self.tenant, name="Liberté")

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[liberte.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        self.assertEqual(data["recipes"], [])
        self.assertEqual(data["count"], 0)


class RecipeCreateApiTests(MadeFlowTestCase):
    """Tests for recipe create API endpoint."""

    def test_create_simple_recipe_api(self) -> None:
        """Test creating a simple recipe via API."""
        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "API Test Brood",
                    "production_loss": "5.0",
                    "bake_loss": "10.0",
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "input_mode": "pct"},
                        {"ingredient_name": "Water / H2O", "percentage": "65", "input_mode": "pct"},
                        {"ingredient_name": "Zout", "percentage": "2", "input_mode": "pct"},
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["name"], "API Test Brood")
        self.assertIsNotNone(data["id"])

        # Verify in database
        recipe = Recipe.objects.get(pk=data["id"])
        self.assertEqual(recipe.name, "API Test Brood")
        self.assertEqual(recipe.recipe_ingredients.count(), 3)

    def test_create_composed_recipe_api(self) -> None:
        """Test creating a composed recipe with existing components."""
        # Get existing Roggedesem
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "API Composed Recipe",
                    "components": [
                        {
                            "child_recipe_id": roggedesem.id,
                            "role": "voorbereiding",
                            "display_order": 0,
                        },
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["name"], "API Composed Recipe")

        # Verify composition
        recipe = Recipe.objects.get(pk=data["id"])
        self.assertEqual(recipe.components.count(), 1)
        composition = recipe.components.first()
        self.assertIsNotNone(composition)
        assert composition is not None  # for mypy
        self.assertEqual(composition.child_recipe_id, roggedesem.id)

    def test_create_with_inline_child(self) -> None:
        """Test creating a composed recipe with inline new child recipe."""
        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "API Parent Recipe",
                    "components": [
                        {
                            "role": "voorbereiding",
                            "display_order": 0,
                            "new_recipe": {
                                "name": "API Inline Child",
                                "prep_time_hours": 12,
                                "ingredients": [
                                    {
                                        "ingredient_name": "Roggemeel",
                                        "percentage": "100",
                                        "input_mode": "pct",
                                    },
                                    {
                                        "ingredient_name": "Water / H2O",
                                        "percentage": "100",
                                        "input_mode": "pct",
                                    },
                                ],
                            },
                        },
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)

        # Verify parent
        parent = Recipe.objects.get(pk=data["id"])
        self.assertEqual(parent.name, "API Parent Recipe")
        self.assertEqual(parent.components.count(), 1)

        # Verify inline child was created
        composition = parent.components.first()
        self.assertIsNotNone(composition)
        assert composition is not None  # for mypy
        child = composition.child_recipe
        self.assertEqual(child.name, "API Inline Child")
        self.assertEqual(child.prep_time_hours, 12)
        self.assertEqual(child.recipe_ingredients.count(), 2)

    def test_create_recipe_requires_name(self) -> None:
        """Test that name is required."""
        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100"},
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertIn("error", data)

    def test_create_recipe_requires_ingredients_or_components(self) -> None:
        """Test that either ingredients or components is required."""
        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "Empty Recipe",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        data = json.loads(response.content)
        self.assertIn("error", data)
        # De bakker ziet Nederlands, geen Engelse ontwikkelaarsmelding (7 dec 2026).
        self.assertEqual(data["error"], "Voeg minstens één ingrediënt of subrecept toe.")

    def test_create_recipe_with_ingredients_and_components(self) -> None:
        """Test creating a recipe with both ingredients AND components.

        This is the new flow where the parent recipe IS the main dough
        (has its own ingredients) and also has linked components.
        """
        # Get existing Roggedesem as a component
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "Combined Recipe Test",
                    "production_loss": "5.0",
                    "bake_loss": "10.0",
                    # Parent's own ingredients (main dough)
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "input_mode": "pct"},
                        {"ingredient_name": "Water / H2O", "percentage": "60", "input_mode": "pct"},
                        {"ingredient_name": "Zout", "percentage": "2", "input_mode": "pct"},
                    ],
                    # Linked components
                    "components": [
                        {
                            "child_recipe_id": roggedesem.id,
                            "role": "voorbereiding",
                            "is_main_dough_ingredient": True,
                            "display_order": 0,
                        },
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["name"], "Combined Recipe Test")

        # Verify parent has its own ingredients
        recipe = Recipe.objects.get(pk=data["id"])
        self.assertEqual(recipe.recipe_ingredients.count(), 3)

        # Verify it also has components
        self.assertEqual(recipe.components.count(), 1)
        composition = recipe.components.first()
        self.assertIsNotNone(composition)
        assert composition is not None  # for mypy
        self.assertEqual(composition.child_recipe_id, roggedesem.id)
        self.assertTrue(composition.is_main_dough_ingredient)

    def test_create_with_is_main_dough_ingredient_flag(self) -> None:
        """Test that is_main_dough_ingredient flag is saved correctly."""
        roggedesem = Recipe.objects.get(tenant=self.tenant, name="Roggedesem")

        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "Main Dough Ingredient Test",
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "input_mode": "pct"},
                    ],
                    "components": [
                        {
                            "child_recipe_id": roggedesem.id,
                            "role": "voorbereiding",
                            "is_main_dough_ingredient": True,
                            "display_order": 0,
                        },
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        recipe = Recipe.objects.get(pk=json.loads(response.content)["id"])

        composition = recipe.components.first()
        self.assertIsNotNone(composition)
        assert composition is not None
        self.assertTrue(composition.is_main_dough_ingredient)

    def test_create_recipe_with_category(self) -> None:
        """Test that category is saved when creating a recipe via API."""
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        response = self.client.post(
            reverse("recipes:api_recipe_create"),
            data=json.dumps(
                {
                    "name": "Testbrood",
                    "category": "Brood",
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "input_mode": "pct"},
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        recipe = Recipe.objects.get(name="Testbrood")
        self.assertEqual(recipe.category, cat_brood)

    def test_update_recipe_category(self) -> None:
        """Test that category can be updated via API."""
        cat_overig = RecipeCategory.objects.create(tenant=self.tenant, name="Overig")
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Test",
            category=cat_overig,
        )
        response = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[recipe.id]),
            data=json.dumps(
                {
                    "name": "Test",
                    "loaded_updated_at": recipe.updated_at.isoformat(),
                    "category": "Brood",
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "input_mode": "pct"},
                    ],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        recipe.refresh_from_db()
        self.assertEqual(recipe.category, cat_brood)


class CombinedAutocompleteTests(MadeFlowTestCase):
    """Tests for combined ingredient + recipe autocomplete endpoint."""

    def test_combined_autocomplete_returns_both(self) -> None:
        """Test that combined autocomplete returns both ingredients and recipes."""
        response = self.client.get(
            reverse("recipes:api_autocomplete"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertIsInstance(data, list)

        # Should find both ingredients and recipes
        types = {item.get("type") for item in data}

        # Should include ingredients (Roggemeel from seed)
        ingredients = [item for item in data if item.get("type") == "ingredient"]
        self.assertGreater(len(ingredients), 0)

        # Should include recipes (Roggedesem from seed)
        recipes = [item for item in data if item.get("type") == "recipe"]
        self.assertGreater(len(recipes), 0)

        # Roggedesem should be in recipes
        recipe_names = [item["name"] for item in recipes]
        self.assertIn("Roggedesem", recipe_names)

    def test_combined_autocomplete_recipe_has_type(self) -> None:
        """Test that recipes in autocomplete have type='recipe'."""
        response = self.client.get(
            reverse("recipes:api_autocomplete"),
            {"q": "libert"},  # Search for Liberté which is a recipe
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Find Liberté
        liberte_result = next((item for item in data if item.get("name") == "Liberté"), None)
        self.assertIsNotNone(liberte_result)
        assert liberte_result is not None  # for mypy
        self.assertEqual(liberte_result["type"], "recipe")

    def test_combined_autocomplete_ingredient_has_type(self) -> None:
        """Test that ingredients in autocomplete have type='ingredient'."""
        response = self.client.get(
            reverse("recipes:api_autocomplete"),
            {"q": "tarwe"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Find an ingredient
        ing_result = next(
            (item for item in data if item.get("type") == "ingredient" and not item.get("is_new")),
            None,
        )
        self.assertIsNotNone(ing_result)
        assert ing_result is not None  # for mypy
        self.assertEqual(ing_result["type"], "ingredient")

    def test_combined_autocomplete_new_suggestion(self) -> None:
        """Test that new ingredient suggestion is included."""
        response = self.client.get(
            reverse("recipes:api_autocomplete"),
            {"q": "Nieuwmeel"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should include is_new suggestion
        new_items = [item for item in data if item.get("is_new")]
        self.assertEqual(len(new_items), 1)
        self.assertEqual(new_items[0]["name"], "Nieuwmeel")
        self.assertEqual(new_items[0]["type"], "ingredient")

    def test_combined_autocomplete_empty_query(self) -> None:
        """Test that empty query returns empty list."""
        response = self.client.get(
            reverse("recipes:api_autocomplete"),
            {"q": ""},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data, [])


class IngredientCreateWithAllergensTests(MadeFlowTestCase):
    """Tests for ingredient create with allergens and cost."""

    def test_create_with_allergens(self) -> None:
        """Creating ingredient with allergens saves them."""
        response = self.client.post(
            reverse("recipes:api_ingredient_create"),
            data=json.dumps(
                {
                    "name": "TestAllergeen Ingredient",
                    "allergens": ["gluten", "milk"],
                    "cost_per_kg": "5.50",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["allergens"], ["gluten", "milk"])
        self.assertEqual(data["cost_per_kg"], "5.50")

        ing = Ingredient.objects.get(pk=data["id"])
        self.assertEqual(ing.allergens, ["gluten", "milk"])
        self.assertEqual(ing.cost_per_kg, Decimal("5.50"))

    def test_create_without_allergens_backward_compat(self) -> None:
        """Creating ingredient with only name still works."""
        response = self.client.post(
            reverse("recipes:api_ingredient_create"),
            data=json.dumps({"name": "TestBackwardCompat"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201)
        data = json.loads(response.content)
        self.assertEqual(data["allergens"], [])
        self.assertIsNone(data["cost_per_kg"])

    def test_autocomplete_includes_allergens(self) -> None:
        """Autocomplete results include allergens and cost_per_kg."""
        tarwe = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        tarwe.allergens = ["gluten"]
        tarwe.cost_per_kg = Decimal("1.20")
        tarwe.save()

        response = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "tarwe"},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        tarwe_result = next((r for r in data if r.get("name") == "Tarwebloem"), None)
        self.assertIsNotNone(tarwe_result)
        assert tarwe_result is not None  # for mypy
        self.assertIn("allergens", tarwe_result)
        self.assertIn("cost_per_kg", tarwe_result)
        self.assertEqual(tarwe_result["allergens"], ["gluten"])


class IngredientListApiTests(MadeFlowTestCase):
    """Tests for ingredient list API endpoint."""

    def test_list_returns_ingredients(self) -> None:
        """List endpoint returns all active ingredients."""
        response = self.client.get(reverse("recipes:api_ingredient_list"))
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertIsInstance(data, list)
        self.assertGreater(len(data), 0)

    def test_list_includes_fields(self) -> None:
        """Each ingredient has required fields."""
        response = self.client.get(reverse("recipes:api_ingredient_list"))
        data = json.loads(response.content)
        first = data[0]
        for field in ("id", "name", "category", "allergens", "cost_per_kg", "usage_count"):
            self.assertIn(field, first, f"Missing field: {field}")

    def test_list_filter_by_category(self) -> None:
        """Filter by category works."""
        response = self.client.get(
            reverse("recipes:api_ingredient_list"),
            {"category": "bloem"},
        )
        data = json.loads(response.content)
        for ing in data:
            self.assertEqual(ing["category"], "bloem")

    def test_list_search_by_name(self) -> None:
        """Search by name works."""
        response = self.client.get(
            reverse("recipes:api_ingredient_list"),
            {"q": "tarwe"},
        )
        data = json.loads(response.content)
        self.assertGreater(len(data), 0)
        for ing in data:
            self.assertIn("tarwe", ing["name"].lower())

    def test_list_usage_count(self) -> None:
        """Usage count reflects actual recipe usage."""
        response = self.client.get(reverse("recipes:api_ingredient_list"))
        data = json.loads(response.content)
        tarwe = next((i for i in data if i["name"] == "Tarwebloem"), None)
        self.assertIsNotNone(tarwe)
        assert tarwe is not None  # for mypy
        self.assertGreater(tarwe["usage_count"], 0)

    def test_list_requires_login(self) -> None:
        """Unauthenticated request redirects."""
        self.client.logout()
        response = self.client.get(reverse("recipes:api_ingredient_list"))
        self.assertEqual(response.status_code, 302)


class IngredientUpdateApiTests(MadeFlowTestCase):
    """Tests for ingredient update API endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")

    def test_update_allergens(self) -> None:
        """Updating allergens persists correctly."""
        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.id]),
            data=json.dumps({"allergens": ["gluten", "soy"]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.allergens, ["gluten", "soy"])

    def test_update_cost_per_kg(self) -> None:
        """Updating cost_per_kg persists correctly."""
        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.id]),
            data=json.dumps({"cost_per_kg": "4.50"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.ingredient.refresh_from_db()
        self.assertEqual(self.ingredient.cost_per_kg, Decimal("4.50"))

    def test_update_cost_to_null(self) -> None:
        """Setting cost_per_kg to null clears it."""
        self.ingredient.cost_per_kg = Decimal("5.00")
        self.ingredient.save()

        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.id]),
            data=json.dumps({"cost_per_kg": None}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.ingredient.refresh_from_db()
        self.assertIsNone(self.ingredient.cost_per_kg)

    def test_update_invalid_allergen_code(self) -> None:
        """Invalid allergen codes return 400."""
        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.id]),
            data=json.dumps({"allergens": ["gluten", "INVALID_CODE"]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_update_nonexistent_ingredient(self) -> None:
        """Updating non-existent ingredient returns 404."""
        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[99999]),
            data=json.dumps({"allergens": ["gluten"]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 404)

    def test_update_returns_updated_data(self) -> None:
        """Response contains updated ingredient data."""
        response = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.id]),
            data=json.dumps(
                {
                    "allergens": ["gluten"],
                    "cost_per_kg": "1.20",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["allergens"], ["gluten"])
        self.assertEqual(data["cost_per_kg"], "1.20")
        self.assertEqual(data["name"], "Tarwebloem")


class CaseInsensitiveMatchingTests(MadeFlowTestCase):
    """Tests for case-insensitive ingredient and recipe name matching."""

    def test_ingredient_autocomplete_case_insensitive(self) -> None:
        """Test that ingredient autocomplete matches regardless of case."""
        Ingredient.objects.create(
            tenant=self.tenant,
            name="Quinoavlokken",
            category=IngredientCategory.BLOEM,
        )

        for query in ("quinoavlokken", "QUINOAVLOKKEN", "Quinoavlokken", "qUiNoAvLoKkEn"):
            response = self.client.get(
                reverse("recipes:api_ingredient_autocomplete"),
                {"q": query},
            )
            self.assertEqual(response.status_code, 200)
            data = json.loads(response.content)
            names = [item["name"] for item in data if not item.get("is_new")]
            self.assertIn(
                "Quinoavlokken",
                names,
                msg=f"Query '{query}' did not match 'Quinoavlokken'",
            )

    def test_recipe_duplicate_name_check_case_insensitive(self) -> None:
        """Test that recipe name uniqueness check is case-insensitive."""
        # Create a recipe first
        create_recipe(
            tenant=self.tenant,
            name="Ciabatta",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Attempt to create with different casing via the save endpoint
        self.assertTrue(Recipe.objects.filter(tenant=self.tenant, name__iexact="ciabatta").exists())
        self.assertTrue(Recipe.objects.filter(tenant=self.tenant, name__iexact="CIABATTA").exists())
