"""Tests for recipe search API (used by product form dropdown)."""

from __future__ import annotations

import json
from decimal import Decimal

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.recipe_create import (
    IngredientInput,
    create_recipe,
)


class RecipeSearchTests(MadeFlowTestCase):
    """Tests for recipe search endpoint."""

    def test_recipe_search(self) -> None:
        """Test searching for 'rogge' finds Roggedesem."""
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertIsInstance(data, list)

        # Should find Roggedesem from seed
        names = [item["name"] for item in data]
        self.assertIn("Roggedesem", names)

        # Check structure
        rogge = next(item for item in data if item["name"] == "Roggedesem")
        self.assertIn("id", rogge)
        self.assertIn("prep_time_hours", rogge)
        self.assertIn("ingredient_count", rogge)
        self.assertIn("used_in", rogge)
        self.assertIn("has_ingredients", rogge)

    def test_recipe_search_shows_usage(self) -> None:
        """Test that search results include used_in information."""
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Roggedesem is used in Liberté (from seed) — used_in is now a count
        rogge = next(item for item in data if item["name"] == "Roggedesem")
        self.assertGreaterEqual(rogge["used_in"], 1)

    def test_recipe_search_includes_allergens(self) -> None:
        """Test that search results include allergens array."""
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        rogge = next(item for item in data if item["name"] == "Roggedesem")
        self.assertIn("allergens", rogge)
        self.assertIsInstance(rogge["allergens"], list)

    def test_recipe_search_includes_ingredients_text(self) -> None:
        """Test that search results include ingredients_text string."""
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        rogge = next(item for item in data if item["name"] == "Roggedesem")
        self.assertIn("ingredients_text", rogge)
        self.assertIsInstance(rogge["ingredients_text"], str)

    def test_recipe_search_ingredients_text_has_no_html_tags(self) -> None:
        """Test that ingredients_text is plain text without HTML tags."""
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "rogge"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        rogge = next(item for item in data if item["name"] == "Roggedesem")
        ingredients_text = rogge.get("ingredients_text", "")
        self.assertNotIn("<strong>", ingredients_text)
        self.assertNotIn("</strong>", ingredients_text)
        self.assertNotRegex(ingredients_text, r"<[^>]+>")

    def test_recipe_search_empty_query(self) -> None:
        """Empty query returns all active recipes (alphabetical) for dropdown."""
        create_recipe(
            tenant=self.tenant,
            name="Zuurdesem",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
            ],
        )
        create_recipe(
            tenant=self.tenant,
            name="Appeltaart",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
            ],
        )

        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": ""},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        names = [r["name"] for r in data]
        self.assertIn("Appeltaart", names)
        self.assertIn("Zuurdesem", names)
        # Alphabetical order
        self.assertLess(names.index("Appeltaart"), names.index("Zuurdesem"))

    def test_recipe_search_empty_excludes_archived(self) -> None:
        """Empty query must skip archived recipes."""
        active = create_recipe(
            tenant=self.tenant,
            name="ActiefBrood",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
            ],
        )
        archived = create_recipe(
            tenant=self.tenant,
            name="OudBrood",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
            ],
        )
        archived.is_active = False
        archived.save(update_fields=["is_active"])

        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": ""},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        ids = [r["id"] for r in data]
        self.assertIn(active.id, ids)
        self.assertNotIn(archived.id, ids)

    def test_recipe_search_empty_caps_at_100(self) -> None:
        """Empty query is capped at 100 recipes."""
        for i in range(105):
            create_recipe(
                tenant=self.tenant,
                name=f"DropdownRecipe {i:03d}",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem",
                        percentage=Decimal("100"),
                    ),
                ],
            )

        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": ""},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertLessEqual(len(data), 100)

    def test_recipe_search_max_10(self) -> None:
        """Test that no more than 10 results are returned."""
        # Create many recipes
        for i in range(15):
            create_recipe(
                tenant=self.tenant,
                name=f"SearchTest Recipe {i}",
                ingredients=[
                    IngredientInput(
                        ingredient_name="Tarwebloem",
                        percentage=Decimal("100"),
                    ),
                ],
            )

        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "searchtest"},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertLessEqual(len(data), 10)

    def test_recipe_search_tenant_isolation(self) -> None:
        """Test that search only returns recipes for the current tenant."""
        # Create a recipe for the current tenant
        create_recipe(
            tenant=self.tenant,
            name="TenantIsolationTest",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Verify we can find our recipe
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "TenantIsolationTest"},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["name"], "TenantIsolationTest")

        # Create recipe with different tenant_id directly in DB
        # (bypassing validation since Tenant is a singleton)
        other_recipe = Recipe.objects.create(
            tenant_id=99999,  # non-existent tenant
            name="OtherTenantRecipe",
            is_active=True,
        )

        # Search should not find the other tenant's recipe
        response = self.client.get(
            reverse("recipes:api_recipe_search"),
            {"q": "OtherTenantRecipe"},
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(len(data), 0)

        # Clean up
        other_recipe.delete()


class RecipeSearchTellingTests(MadeFlowTestCase):
    """Filmsessie 9 dec 2026 (18/19): de kiezer bij + Subrecept toonde "18 ing." bij een recept met
    2 ingrediënten dat 9 keer gebruikt wordt; twee Counts in één query vermenigvuldigden elkaar."""

    def test_ingredienten_en_gebruik_tellen_los(self) -> None:
        from recipes.models import Ingredient, RecipeComposition, RecipeIngredient

        rozijn = Recipe.objects.create(tenant=self.tenant, name="Rozijnen geweld")
        for naam in ("Rozijnen", "Rozijnwater"):
            RecipeIngredient.objects.create(
                recipe=rozijn,
                ingredient=Ingredient.objects.create(tenant=self.tenant, name=naam),
                amount_grams=Decimal("100"),
            )
        for i in range(9):
            brood = Recipe.objects.create(tenant=self.tenant, name=f"Rozijnbrood {i}")
            RecipeComposition.objects.create(
                parent_recipe=brood, child_recipe=rozijn, amount_grams=Decimal("50")
            )
        data = self.client.get(reverse("recipes:api_recipe_search"), {"q": "Rozijnen geweld"})
        rij = next(r for r in data.json() if r["id"] == rozijn.pk)
        self.assertEqual((rij["ingredient_count"], rij["used_in"]), (2, 9))

    def test_zoeken_op_id_vindt_recept_met_meer_dan_tien_naamgenoten(self) -> None:
        """Rozijnenbrood 172 (10 dec 2026): de naamzoeker geeft 10 treffers, het recept viel erbuiten.

        "Opnieuw synchroniseren" zoekt nu op het id van het gekoppelde recept.
        """
        for i in range(12):
            Recipe.objects.create(tenant=self.tenant, name=f"Rozijnenbrood {i:02d}")
        doel = Recipe.objects.create(tenant=self.tenant, name="Rozijnenbrood zzz")
        op_naam = self.client.get(reverse("recipes:api_recipe_search"), {"q": "Rozijnenbrood"})
        self.assertNotIn(doel.pk, [r["id"] for r in op_naam.json()])

        op_id = self.client.get(reverse("recipes:api_recipe_search"), {"id": str(doel.pk)})
        self.assertEqual([r["id"] for r in op_id.json()], [doel.pk])

    def test_zoeken_op_id_vindt_geen_recept_van_een_andere_tenant(self) -> None:
        from core.models import Tenant

        andere = Tenant.objects.create(name="Elders", slug="elders-zoek-id")
        vreemd = Recipe.objects.create(tenant=andere, name="Vreemd recept")
        antwoord = self.client.get(reverse("recipes:api_recipe_search"), {"id": str(vreemd.pk)})
        self.assertEqual(antwoord.json(), [])
