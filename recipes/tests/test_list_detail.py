"""
Tests for recipe list and detail views.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeComposition, RecipeIngredient


class RecipeListViewTests(TestCase):
    """Tests for the recipe list view."""

    def setUp(self) -> None:
        """Set up test data."""
        # Clean existing recipe data to get a clean slate
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_recipe_list_view_returns_200(self) -> None:
        """Test that recipe list view returns 200."""
        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recepten")

    def test_recipe_list_shows_recipes(self) -> None:
        """Test that recipe list displays recipes."""
        Recipe.objects.create(tenant=self.tenant, name="Focaccia Test")
        Recipe.objects.create(tenant=self.tenant, name="Ciabatta Test")

        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Focaccia Test")
        self.assertContains(response, "Ciabatta Test")

    def test_recipe_list_empty_state(self) -> None:
        """Test empty state when no recipes exist shows weetje markup."""
        # Ensure no recipes exist
        Recipe.objects.all().delete()

        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertEqual(response.status_code, 200)
        # Client-side Alpine empty state with weetje rotation
        self.assertContains(response, "Wist je dat...")
        self.assertContains(response, "Ben je wakker, Bakker?")
        self.assertContains(response, "+ Nieuw recept")

    def test_recipe_list_has_new_recipe_button(self) -> None:
        """Test that list has button to create new recipe (detail-scherm)."""
        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertContains(response, "+ Nieuw recept")
        # Sinds Fase 2: knop wijst naar het nieuwe detail-scherm (recipes/nieuw/).
        self.assertContains(response, reverse("recipes:recipe_detail_new"))

    def test_recipe_list_shows_category_badge(self) -> None:
        """Test that recipe list shows category badges in JSON data."""
        cat = RecipeCategory.objects.create(tenant=self.tenant, name="Brood", color="#5a8a4a")
        Recipe.objects.create(tenant=self.tenant, name="Simple Recipe Test", category=cat)

        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertContains(response, "Brood")

    def test_recipe_list_shows_component_count(self) -> None:
        """Test that composed recipes include component count in JSON."""
        parent = Recipe.objects.create(tenant=self.tenant, name="Composed Recipe Test")
        child = Recipe.objects.create(tenant=self.tenant, name="Child Recipe Test")
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            role="overig",
        )

        response = self.client.get(reverse("recipes:recipe_list"))

        data = response.context["recipes_data"]
        parent_data = next(r for r in data if r["name"] == "Composed Recipe Test")
        self.assertEqual(parent_data["component_count"], 1)

    def test_recipe_list_shows_ingredient_count(self) -> None:
        """Test that recipe JSON includes ingredient count."""

        recipe = Recipe.objects.create(tenant=self.tenant, name="Test Recipe Ing")
        ing = Ingredient.objects.create(tenant=self.tenant, name="Test Flour")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=ing, percentage=100)

        response = self.client.get(reverse("recipes:recipe_list"))

        recipes_data = response.context["recipes_data"]
        recipe_data = next(r for r in recipes_data if r["name"] == "Test Recipe Ing")
        self.assertEqual(recipe_data["ingredient_count"], 1)

    def test_recipe_list_shows_usage_count(self) -> None:
        """Test that recipe JSON includes usage count."""

        # Create child recipe used in parent
        child = Recipe.objects.create(tenant=self.tenant, name="Voordeeg Test")
        parent = Recipe.objects.create(tenant=self.tenant, name="Brood Test")
        RecipeComposition.objects.create(
            parent_recipe=parent, child_recipe=child, role="voorbereiding"
        )

        response = self.client.get(reverse("recipes:recipe_list"))

        recipes_data = response.context["recipes_data"]
        child_data = next(r for r in recipes_data if r["name"] == "Voordeeg Test")
        self.assertEqual(child_data["used_in_count"], 1)

    def test_recipe_list_excludes_inactive_recipes(self) -> None:
        """Test that inactive recipes are not shown."""
        Recipe.objects.create(tenant=self.tenant, name="Active Recipe Test", is_active=True)
        Recipe.objects.create(tenant=self.tenant, name="Inactive Recipe Test", is_active=False)

        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertContains(response, "Active Recipe Test")
        self.assertNotContains(response, "Inactive Recipe Test")

    def test_recipe_list_context_has_recipes_json(self) -> None:
        """Test that context includes recipes_data with recipe data."""
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        Recipe.objects.create(tenant=self.tenant, name="Testbrood", category=cat_brood)
        response = self.client.get(reverse("recipes:recipe_list"))
        self.assertIn("recipes_data", response.context)

    def test_recipes_json_has_required_fields(self) -> None:
        """Test that recipes_data entries contain all required fields."""
        cat = RecipeCategory.objects.create(tenant=self.tenant, name="Brood", color="#5a8a4a")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Testbrood JSON",
            category=cat,
            final_weight=780,
            batch_g=7800,
        )
        ing = Ingredient.objects.create(tenant=self.tenant, name="Bloem JSON Test")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=ing, percentage=100)

        response = self.client.get(reverse("recipes:recipe_list"))
        data = response.context["recipes_data"]
        entry = next(r for r in data if r["name"] == "Testbrood JSON")

        self.assertEqual(entry["id"], recipe.id)
        self.assertEqual(entry["category_name"], "Brood")
        self.assertEqual(entry["category_color"], "#5a8a4a")
        self.assertIsNone(entry["product_name"])
        self.assertEqual(entry["yield_qty"], "7800.00")  # de batch, niet het stuk (R16g)
        # Zoals het scherm, met komma en eenheid (klikproef 9 dec, de productowner "4a": stond "7800.00g").
        self.assertEqual(entry["yield_tekst"], "7,800 kg")
        self.assertEqual(entry["ingredient_count"], 1)
        self.assertEqual(entry["component_count"], 0)
        self.assertEqual(entry["used_in_count"], 0)
        self.assertIn("updated_at", entry)
        self.assertTrue(entry["is_active"])

    def test_recipes_json_no_category(self) -> None:
        """Test that recipes without category have null category fields."""

        Recipe.objects.create(tenant=self.tenant, name="Uncategorized")
        response = self.client.get(reverse("recipes:recipe_list"))
        data = response.context["recipes_data"]
        entry = next(r for r in data if r["name"] == "Uncategorized")

        self.assertIsNone(entry["category_name"])
        self.assertIsNone(entry["category_color"])

    def test_tab_counts(self) -> None:
        """Test that tab_counts contains correct counts."""
        Recipe.objects.create(tenant=self.tenant, name="Active 1", is_active=True)
        Recipe.objects.create(tenant=self.tenant, name="Active 2", is_active=True)
        Recipe.objects.create(tenant=self.tenant, name="Archived 1", is_active=False)

        response = self.client.get(reverse("recipes:recipe_list"))
        tab_counts = response.context["tab_counts"]

        self.assertEqual(tab_counts["all"], 2)
        self.assertEqual(tab_counts["linked"], 0)
        self.assertEqual(tab_counts["archived"], 1)

    def test_context_has_categories(self) -> None:
        """Test that context includes categories queryset."""
        RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        RecipeCategory.objects.create(tenant=self.tenant, name="Gebak")

        response = self.client.get(reverse("recipes:recipe_list"))
        categories = response.context["categories"]

        self.assertEqual(categories.count(), 2)
        names = set(categories.values_list("name", flat=True))
        self.assertEqual(names, {"Brood", "Gebak"})

    def test_recipe_list_archived(self) -> None:
        """Test archived tab returns 200 with show_archived context."""
        response = self.client.get(reverse("recipes:recipe_list") + "?archived=1")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["show_archived"])

    def test_recipe_list_requires_login(self) -> None:
        """Test that recipe list requires login."""
        self.client.logout()

        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)  # type: ignore[attr-defined]


class RecipeDeleteViewTests(TestCase):
    """Tests for the recipe delete view."""

    def setUp(self) -> None:
        """Set up test data."""
        # Clean existing recipe data to get a clean slate
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

        self.recipe = Recipe.objects.create(tenant=self.tenant, name="To Delete Test")

    def test_recipe_delete_soft_deletes(self) -> None:
        """Test that delete sets is_active=False."""
        response = self.client.post(reverse("recipes:recipe_delete", kwargs={"pk": self.recipe.pk}))

        self.recipe.refresh_from_db()
        self.assertFalse(self.recipe.is_active)
        self.assertRedirects(response, reverse("recipes:recipe_list"))

    def test_recipe_delete_shows_success_message(self) -> None:
        """Test that delete shows success message."""
        response = self.client.post(
            reverse("recipes:recipe_delete", kwargs={"pk": self.recipe.pk}),
            follow=True,
        )

        messages_list = list(response.context["messages"])
        self.assertTrue(len(messages_list) > 0)
        self.assertIn("gearchiveerd", str(messages_list[0]))

    def test_recipe_archive_allowed_if_used(self) -> None:
        """Test that archiving is allowed even if recipe is used by others (W5)."""
        parent = Recipe.objects.create(tenant=self.tenant, name="Parent Delete Test")
        RecipeComposition.objects.create(
            parent_recipe=parent, child_recipe=self.recipe, role="overig"
        )

        response = self.client.post(
            reverse("recipes:recipe_delete", kwargs={"pk": self.recipe.pk}),
            follow=True,
        )

        self.recipe.refresh_from_db()
        self.assertFalse(self.recipe.is_active)  # Archived

        messages_list = list(response.context["messages"])
        self.assertTrue(len(messages_list) > 0)
        self.assertIn("gearchiveerd", str(messages_list[0]))

    def test_recipe_delete_requires_post(self) -> None:
        """Test that delete requires POST method."""
        response = self.client.get(reverse("recipes:recipe_delete", kwargs={"pk": self.recipe.pk}))

        self.assertEqual(response.status_code, 405)  # Method not allowed

    def test_recipe_delete_requires_login(self) -> None:
        """Test that delete requires login."""
        self.client.logout()

        response = self.client.post(reverse("recipes:recipe_delete", kwargs={"pk": self.recipe.pk}))

        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response.url)  # type: ignore[attr-defined]


class SidebarLinkTests(TestCase):
    """Tests for the sidebar recipe link."""

    def setUp(self) -> None:
        """Set up test data."""
        # Clean existing recipe data to get a clean slate
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_sidebar_link_present(self) -> None:
        """Test that Recepten link is present in sidebar."""
        response = self.client.get(reverse("recipes:recipe_list"))

        self.assertContains(response, "Recepten")
        self.assertContains(response, reverse("recipes:recipe_list"))

    def test_sidebar_link_active_on_recipe_list(self) -> None:
        """Test that sidebar link is active on recipe list page."""
        response = self.client.get(reverse("recipes:recipe_list"))

        # Groep "Assortiment" in de zijbalk (PLAN_BACKOFFICE_OPRUIMEN COMMIT_6).
        html = " ".join(response.content.decode().split())
        self.assertIn('href="/recipes/" class="sidebar-link active"', html)


class RecipeDetailAPITests(TestCase):
    """Tests for the recipe detail API category field."""

    def setUp(self) -> None:
        """Set up test data."""
        RecipeIngredient.objects.all().delete()
        RecipeComposition.objects.all().delete()
        Recipe.objects.all().delete()

        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_detail_api_includes_category(self) -> None:
        """Test that recipe detail API returns category field."""
        cat_brood = RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Focaccia",
            category=cat_brood,
        )
        response = self.client.get(f"/recipes/api/recipes/{recipe.id}/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["category"], "Brood")
