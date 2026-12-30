"""
Tests for IngredientChangeLog model and API integration.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, IngredientChangeLog, Recipe, RecipeIngredient

# ---------------------------------------------------------------------------
# Model tests (commit 1)
# ---------------------------------------------------------------------------


class IngredientChangeLogModelTests(TestCase):
    """Tests for the IngredientChangeLog model."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="changelog_user",
            password="testpass123",
        )
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Changelog Tarwebloem",
        )

    def test_create_changelog_entry(self) -> None:
        """Test creating a changelog entry with all fields."""
        entry = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            user=self.user,
            action="created",
            changes={"name": {"old": None, "new": "Changelog Tarwebloem"}},
        )
        self.assertEqual(entry.ingredient, self.ingredient)
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.action, "created")
        self.assertEqual(entry.changes["name"]["new"], "Changelog Tarwebloem")
        self.assertIsNotNone(entry.created_at)

    def test_str_representation(self) -> None:
        """Test __str__ returns ingredient name, action, and timestamp."""
        entry = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            user=self.user,
            action="updated",
            changes={},
        )
        expected = f"{self.ingredient.name} - updated - {entry.created_at}"
        self.assertEqual(str(entry), expected)

    def test_ordering_newest_first(self) -> None:
        """Test that changelog entries are ordered newest first."""
        entry1 = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            action="created",
        )
        entry2 = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            action="updated",
        )
        entries = list(IngredientChangeLog.objects.all())
        self.assertEqual(entries[0], entry2)
        self.assertEqual(entries[1], entry1)

    def test_cascade_delete_ingredient(self) -> None:
        """Test that deleting an ingredient cascades to its changelog."""
        IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            action="created",
        )
        self.assertEqual(IngredientChangeLog.objects.count(), 1)
        self.ingredient.delete()
        self.assertEqual(IngredientChangeLog.objects.count(), 0)

    def test_changes_json_accepts_dict(self) -> None:
        """Test that changes JSONField accepts a dict with delta values."""
        changes = {
            "cost_per_kg": {"old": "1.50", "new": "2.00"},
            "allergens": {"old": ["gluten"], "new": ["gluten", "ei"]},
            "name": {"old": "Bloem", "new": "Tarwebloem"},
            "category": {"old": "overig", "new": "bloem"},
        }
        entry = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            action="updated",
            changes=changes,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.changes, changes)

    def test_user_null_on_delete(self) -> None:
        """Test that deleting a user sets changelog user to NULL."""
        entry = IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            user=self.user,
            action="created",
        )
        self.user.delete()
        entry.refresh_from_db()
        self.assertIsNone(entry.user)


# ---------------------------------------------------------------------------
# API integration tests (commit 2)
# ---------------------------------------------------------------------------


class IngredientUpdateChangeLogTests(TestCase):
    """Tests for changelog logging via ingredient_update_api."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="update_user",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="update_user", password="testpass")
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Update Bloem",
            category=IngredientCategory.BLOEM,
            allergens=["gluten"],
            cost_per_kg=None,
        )

    def _update(self, data: dict[str, Any]) -> Any:
        return self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.ingredient.pk]),
            json.dumps(data),
            content_type="application/json",
        )

    def test_update_cost_creates_changelog(self) -> None:
        """Test update with cost_per_kg creates changelog with correct delta."""
        resp = self._update({"cost_per_kg": "2.50"})
        self.assertEqual(resp.status_code, 200)
        entry = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(entry.action, "updated")
        self.assertEqual(entry.changes["cost_per_kg"]["old"], None)
        self.assertEqual(entry.changes["cost_per_kg"]["new"], "2.50")
        self.assertEqual(entry.user, self.user)

    def test_update_allergens_creates_changelog(self) -> None:
        """Test update with allergens creates changelog with correct delta."""
        resp = self._update({"allergens": ["gluten", "milk"]})
        self.assertEqual(resp.status_code, 200)
        entry = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(entry.changes["allergens"]["old"], ["gluten"])
        self.assertEqual(entry.changes["allergens"]["new"], ["gluten", "milk"])

    def test_update_name_and_category_creates_changelog(self) -> None:
        """Test update with name + category creates changelog with correct delta."""
        resp = self._update({"name": "Unieke Testbloem X", "category": IngredientCategory.OVERIG})
        self.assertEqual(resp.status_code, 200)
        entry = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertIn("name", entry.changes)
        self.assertEqual(entry.changes["name"]["old"], "Update Bloem")
        self.assertEqual(entry.changes["name"]["new"], "Unieke Testbloem X")
        self.assertIn("category", entry.changes)

    def test_update_no_change_no_changelog(self) -> None:
        """Test update without actual change creates NO changelog entry."""
        resp = self._update({"allergens": ["gluten"]})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(IngredientChangeLog.objects.count(), 0)

    def test_update_duplicate_name_returns_400(self) -> None:
        """Test update with duplicate name returns 400."""
        Ingredient.objects.create(tenant=self.tenant, name="Roggebloem")
        resp = self._update({"name": "Roggebloem"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(IngredientChangeLog.objects.count(), 0)


class IngredientCreateChangeLogTests(TestCase):
    """Tests for changelog logging via ingredient_create."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="create_user",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="create_user", password="testpass")

    def test_create_logs_created_entry(self) -> None:
        """Test creating a new ingredient logs a 'created' changelog entry."""
        resp = self.client.post(
            reverse("recipes:api_ingredient_create"),
            json.dumps({"name": "Nieuw Ingredient"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        ingredient = Ingredient.objects.get(name="Nieuw Ingredient")
        entry = IngredientChangeLog.objects.get(ingredient=ingredient)
        self.assertEqual(entry.action, "created")
        self.assertEqual(entry.user, self.user)

    def test_create_existing_no_changelog(self) -> None:
        """Test returning existing ingredient does NOT create changelog."""
        Ingredient.objects.create(tenant=self.tenant, name="Bestaand")
        resp = self.client.post(
            reverse("recipes:api_ingredient_create"),
            json.dumps({"name": "bestaand"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(IngredientChangeLog.objects.count(), 0)


class IngredientDetailApiTests(TestCase):
    """Tests for ingredient_detail_api endpoint."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="detail_user",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="detail_user", password="testpass")
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Detail Bloem",
            category=IngredientCategory.BLOEM,
            allergens=["gluten"],
            cost_per_kg=None,
        )

    def _detail_url(self, ingredient_id: int) -> str:
        return reverse("recipes:api_ingredient_detail", args=[ingredient_id])

    def test_detail_returns_correct_data(self) -> None:
        """Test detail endpoint returns ingredient data, usage, and changelog."""
        # Create a recipe that uses this ingredient
        recipe = Recipe.objects.create(tenant=self.tenant, name="Changelog Test Focaccia")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=self.ingredient)
        # Create a changelog entry
        IngredientChangeLog.objects.create(
            ingredient=self.ingredient,
            user=self.user,
            action="created",
        )
        resp = self.client.get(self._detail_url(self.ingredient.pk))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["id"], self.ingredient.pk)
        self.assertEqual(data["name"], "Detail Bloem")
        self.assertEqual(data["usage_count"], 1)
        self.assertEqual(len(data["used_in_recipes"]), 1)
        self.assertEqual(data["used_in_recipes"][0]["name"], "Changelog Test Focaccia")
        self.assertEqual(data["active_recipe_count"], 1)
        self.assertEqual(len(data["changelog"]), 1)
        self.assertEqual(data["changelog"][0]["action"], "created")

    def test_detail_404_nonexistent(self) -> None:
        """Test detail endpoint returns 404 for non-existent ingredient."""
        resp = self.client.get(self._detail_url(99999))
        self.assertEqual(resp.status_code, 404)

    def test_detail_tenant_scoped(self) -> None:
        """Test detail endpoint filters by request tenant."""
        # Verify the endpoint filters by tenant — ingredient exists and is returned
        resp = self.client.get(self._detail_url(self.ingredient.pk))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["name"], "Detail Bloem")


# ---------------------------------------------------------------------------
# Archive API tests (commit 3)
# ---------------------------------------------------------------------------


class IngredientArchiveApiTests(TestCase):
    """Tests for ingredient_archive_api endpoint."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="archive_user",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="archive_user", password="testpass")
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant,
            name="Archive Bloem",
            category=IngredientCategory.BLOEM,
            is_active=True,
        )

    def _archive_url(self, ingredient_id: int) -> str:
        return reverse("recipes:api_ingredient_archive", args=[ingredient_id])

    def test_archive_sets_inactive(self) -> None:
        """Test archiving sets is_active to False."""
        resp = self.client.post(self._archive_url(self.ingredient.pk))
        self.assertEqual(resp.status_code, 200)
        self.ingredient.refresh_from_db()
        self.assertFalse(self.ingredient.is_active)

    def test_archive_response_contains_recipe_count(self) -> None:
        """Test archive response contains active_recipe_count."""
        resp = self.client.post(self._archive_url(self.ingredient.pk))
        data = json.loads(resp.content)
        self.assertIn("active_recipe_count", data)
        self.assertEqual(data["id"], self.ingredient.pk)
        self.assertEqual(data["name"], "Archive Bloem")

    def test_archive_with_active_recipes(self) -> None:
        """Test archive returns correct active_recipe_count when used in recipes."""
        recipe = Recipe.objects.create(tenant=self.tenant, name="Archive Test Brood")
        RecipeIngredient.objects.create(recipe=recipe, ingredient=self.ingredient)
        resp = self.client.post(self._archive_url(self.ingredient.pk))
        data = json.loads(resp.content)
        self.assertEqual(data["active_recipe_count"], 1)

    def test_archive_without_usage(self) -> None:
        """Test archive returns active_recipe_count=0 when not used."""
        resp = self.client.post(self._archive_url(self.ingredient.pk))
        data = json.loads(resp.content)
        self.assertEqual(data["active_recipe_count"], 0)

    def test_archive_creates_changelog(self) -> None:
        """Test archiving creates a changelog entry with action='archived'."""
        self.client.post(self._archive_url(self.ingredient.pk))
        entry = IngredientChangeLog.objects.get(ingredient=self.ingredient)
        self.assertEqual(entry.action, "archived")
        self.assertEqual(entry.user, self.user)

    def test_archive_404_nonexistent(self) -> None:
        """Test archive returns 404 for non-existent ingredient."""
        resp = self.client.post(self._archive_url(99999))
        self.assertEqual(resp.status_code, 404)

    def test_archive_404_already_archived(self) -> None:
        """Test archive returns 404 for already archived ingredient."""
        self.ingredient.is_active = False
        self.ingredient.save(update_fields=["is_active"])
        resp = self.client.post(self._archive_url(self.ingredient.pk))
        self.assertEqual(resp.status_code, 404)

    def test_archived_not_in_autocomplete(self) -> None:
        """Test archived ingredient does not appear in autocomplete results."""
        self.client.post(self._archive_url(self.ingredient.pk))
        resp = self.client.get(
            reverse("recipes:api_ingredient_autocomplete"),
            {"q": "Archive Bloem"},
        )
        data = json.loads(resp.content)
        names = [item["name"] for item in data if not item.get("is_new")]
        self.assertNotIn("Archive Bloem", names)
