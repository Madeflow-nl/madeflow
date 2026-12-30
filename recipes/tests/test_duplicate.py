"""
Tests for recipe duplicate and archive API endpoints.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient


class RecipeDuplicateAPITests(TestCase):
    """Tests for the recipe duplicate API."""

    def setUp(self) -> None:
        """Set up test data."""
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="testuser", password="testpass")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_duplicate_simple_recipe(self) -> None:
        """Duplicating a simple recipe copies name, ingredients."""
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Focaccia",
            category=cat_brood,
        )
        ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Bloem",
            category="bloem",
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingredient,
            amount_grams=Decimal("500"),
            input_mode="gram",
        )
        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/duplicate/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["name"], "Kopie van Focaccia")
        # Verify copy exists
        copy = Recipe.objects.get(pk=data["id"])
        self.assertEqual(copy.recipe_ingredients.count(), 1)
        # Regressie: redirect_url moet naar een bestaande route wijzen, geen 404.
        # Sinds Fase 2 is dat het detail-scherm.
        self.assertEqual(data["redirect_url"], f"/recipes/{copy.id}/")
        self.assertEqual(self.client.get(data["redirect_url"]).status_code, 200)

    def test_tweede_kopie_krijgt_een_vrije_naam(self) -> None:
        """Bestaat "Kopie van X" al (ook gearchiveerd), dan wordt het "Kopie van X (2)"."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Broodje aap", final_weight=800)
        namen = []
        for _ in range(3):
            response = self.client.post(f"/recipes/api/recipes/{recipe.id}/duplicate/")
            self.assertEqual(response.status_code, 200)
            namen.append(response.json()["name"])
        self.assertEqual(
            namen,
            ["Kopie van Broodje aap", "Kopie van Broodje aap (2)", "Kopie van Broodje aap (3)"],
        )

    def test_duplicate_composed_recipe(self) -> None:
        """Duplicating a composed recipe copies compositions."""
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        cat_voordeeg = RecipeCategory.objects.create(tenant=self.tenant, name="Voordeeg")
        parent = Recipe.objects.create(
            tenant=self.tenant,
            name="Liberte",
            category=cat_brood,
        )
        child = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg",
            category=cat_voordeeg,
        )
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            role="voorbereiding",
        )
        response = self.client.post(f"/recipes/api/recipes/{parent.id}/duplicate/")
        self.assertEqual(response.status_code, 200)
        copy = Recipe.objects.get(pk=response.json()["id"])
        self.assertEqual(copy.components.count(), 1)
        comp = copy.components.first()
        assert comp is not None
        self.assertEqual(comp.child_recipe, child)

    def test_duplicate_copies_ingredient_details(self) -> None:
        """Duplicating copies all ingredient fields (grams, percentage, is_flour, order)."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Detail Test")
        ing = Ingredient.objects.create(tenant=self.tenant, name="Testbloem Dup", category="bloem")
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ing,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            input_mode="gram",
            is_flour=True,
            display_order=3,
        )

        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/duplicate/")
        copy = Recipe.objects.get(pk=response.json()["id"])
        ri = copy.recipe_ingredients.first()
        assert ri is not None
        self.assertEqual(ri.amount_grams, Decimal("500"))
        self.assertEqual(ri.percentage, Decimal("100"))
        self.assertTrue(ri.is_flour)
        self.assertEqual(ri.display_order, 3)

    def test_duplicate_copies_composition_details(self) -> None:
        """Duplicating copies composition fields (role, is_main_dough_ingredient, amount_grams)."""
        parent = Recipe.objects.create(tenant=self.tenant, name="Parent")
        child = Recipe.objects.create(tenant=self.tenant, name="Child")
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            amount_grams=Decimal("245"),
            display_order=1,
        )

        response = self.client.post(f"/recipes/api/recipes/{parent.id}/duplicate/")
        copy = Recipe.objects.get(pk=response.json()["id"])
        comp = copy.components.first()
        assert comp is not None
        self.assertEqual(comp.role, "voorbereiding")
        self.assertTrue(comp.is_main_dough_ingredient)
        self.assertEqual(comp.amount_grams, Decimal("245"))
        self.assertEqual(comp.display_order, 1)

    def test_duplicate_inactive_recipe_returns_404(self) -> None:
        """Duplicating an archived recipe returns 404."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Archived", is_active=False)
        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/duplicate/")
        self.assertEqual(response.status_code, 404)

    def test_duplicate_nonexistent_recipe(self) -> None:
        """Duplicating a non-existent recipe returns 404."""
        response = self.client.post("/recipes/api/recipes/9999/duplicate/")
        self.assertEqual(response.status_code, 404)

    def test_duplicate_requires_post(self) -> None:
        """Duplicate endpoint requires POST method."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Test")
        response = self.client.get(f"/recipes/api/recipes/{recipe.id}/duplicate/")
        self.assertEqual(response.status_code, 405)

    def test_duplicate_requires_login(self) -> None:
        """Duplicate endpoint requires authentication."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Test")
        self.client.logout()
        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/duplicate/")
        self.assertEqual(response.status_code, 302)


class RecipeArchiveAPITests(TestCase):
    """Tests for the recipe archive API."""

    def setUp(self) -> None:
        """Set up test data."""
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="testuser", password="testpass")
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_archive_recipe(self) -> None:
        """Archiving sets is_active=False and returns JSON."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Focaccia")

        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/archive/")

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], recipe.id)
        self.assertEqual(data["name"], "Focaccia")

        recipe.refresh_from_db()
        self.assertFalse(recipe.is_active)

    def test_archive_nonexistent_returns_404(self) -> None:
        """Archiving a non-existent recipe returns 404."""
        response = self.client.post("/recipes/api/recipes/9999/archive/")
        self.assertEqual(response.status_code, 404)

    def test_archive_already_archived_returns_404(self) -> None:
        """Archiving an already-archived recipe returns 404."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Old", is_active=False)
        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/archive/")
        self.assertEqual(response.status_code, 404)

    def test_archive_requires_post(self) -> None:
        """Archive endpoint requires POST method."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Test")
        response = self.client.get(f"/recipes/api/recipes/{recipe.id}/archive/")
        self.assertEqual(response.status_code, 405)

    def test_archive_requires_login(self) -> None:
        """Archive endpoint requires authentication."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Test")
        self.client.logout()
        response = self.client.post(f"/recipes/api/recipes/{recipe.id}/archive/")
        self.assertEqual(response.status_code, 302)

    def test_archive_idempotent_check(self) -> None:
        """Archiving twice: second attempt returns 404 since already archived."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Test")

        response1 = self.client.post(f"/recipes/api/recipes/{recipe.id}/archive/")
        self.assertEqual(response1.status_code, 200)

        response2 = self.client.post(f"/recipes/api/recipes/{recipe.id}/archive/")
        self.assertEqual(response2.status_code, 404)
