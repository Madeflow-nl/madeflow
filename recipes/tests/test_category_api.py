"""Tests for RecipeCategory CRUD API endpoints and tenant isolation."""

from __future__ import annotations

import json

from django.test import override_settings
from django.urls import reverse

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from recipes.models import Recipe, RecipeCategory


class CategoryListApiTest(MadeFlowTestCase):
    """GET /recipes/api/categories/ — list with recipe_count."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_brood = RecipeCategory.objects.create(
            tenant=self.tenant, name="Brood", color="#e74c3c", display_order=1
        )
        self.cat_gebak = RecipeCategory.objects.create(
            tenant=self.tenant, name="Gebak", color="#3498db", display_order=2
        )
        # One active recipe linked to Brood
        Recipe.objects.create(
            tenant=self.tenant, name="Volkoren", category=self.cat_brood, is_active=True
        )
        # One archived recipe linked to Brood (should not count)
        Recipe.objects.create(
            tenant=self.tenant, name="Oud brood", category=self.cat_brood, is_active=False
        )

    def test_list_returns_categories_with_recipe_count(self) -> None:
        resp = self.client.get(reverse("recipes:api_category_list"))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(len(data), 2)
        brood = data[0]
        self.assertEqual(brood["name"], "Brood")
        self.assertEqual(brood["recipe_count"], 1)
        gebak = data[1]
        self.assertEqual(gebak["name"], "Gebak")
        self.assertEqual(gebak["recipe_count"], 0)

    def test_list_ordered_by_display_order(self) -> None:
        resp = self.client.get(reverse("recipes:api_category_list"))
        data = json.loads(resp.content)
        self.assertEqual(data[0]["display_order"], 1)
        self.assertEqual(data[1]["display_order"], 2)


class CategoryDetailApiTest(MadeFlowTestCase):
    """GET /recipes/api/categories/<pk>/detail/ — detail with recipes."""

    def setUp(self) -> None:
        super().setUp()
        self.cat = RecipeCategory.objects.create(
            tenant=self.tenant, name="Brood", color="#e74c3c", display_order=1
        )
        self.recipe_active = Recipe.objects.create(
            tenant=self.tenant, name="Volkoren", category=self.cat, is_active=True
        )
        Recipe.objects.create(tenant=self.tenant, name="Oud", category=self.cat, is_active=False)

    def test_detail_returns_active_recipes(self) -> None:
        resp = self.client.get(reverse("recipes:api_category_detail", args=[self.cat.pk]))
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["name"], "Brood")
        self.assertEqual(data["color"], "#e74c3c")
        self.assertEqual(len(data["recipes"]), 1)
        self.assertEqual(data["recipes"][0]["name"], "Volkoren")

    def test_detail_404_for_nonexistent(self) -> None:
        resp = self.client.get(reverse("recipes:api_category_detail", args=[99999]))
        self.assertEqual(resp.status_code, 404)


class CategoryCreateApiTest(MadeFlowTestCase):
    """POST /recipes/api/categories/create/ — create with validation."""

    def test_create_success(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data=json.dumps({"name": "Brood", "color": "#e74c3c", "display_order": 1}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        data = json.loads(resp.content)
        self.assertEqual(data["name"], "Brood")
        self.assertEqual(data["color"], "#e74c3c")
        self.assertTrue(RecipeCategory.objects.filter(tenant=self.tenant, name="Brood").exists())

    def test_create_default_color(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data=json.dumps({"name": "Zoet"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        data = json.loads(resp.content)
        self.assertEqual(data["color"], "#9a8d7e")

    def test_create_duplicate_name_rejected(self) -> None:
        RecipeCategory.objects.create(tenant=self.tenant, name="Brood")
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data=json.dumps({"name": "brood"}),  # case-insensitive
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("bestaat al", json.loads(resp.content)["error"])

    def test_create_empty_name_rejected(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data=json.dumps({"name": "  "}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_name_too_long_rejected(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data=json.dumps({"name": "A" * 51}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_create_invalid_json_rejected(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_create"),
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)


class CategoryUpdateApiTest(MadeFlowTestCase):
    """POST /recipes/api/categories/<pk>/update/ — update with validation."""

    def setUp(self) -> None:
        super().setUp()
        self.cat = RecipeCategory.objects.create(
            tenant=self.tenant, name="Brood", color="#e74c3c", display_order=1
        )

    def test_update_name_and_color(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[self.cat.pk]),
            data=json.dumps({"name": "Gebak", "color": "#3498db"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["name"], "Gebak")
        self.assertEqual(data["color"], "#3498db")

    def test_update_partial(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[self.cat.pk]),
            data=json.dumps({"display_order": 5}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.cat.refresh_from_db()
        self.assertEqual(self.cat.display_order, 5)
        self.assertEqual(self.cat.name, "Brood")  # unchanged

    def test_update_duplicate_name_rejected(self) -> None:
        RecipeCategory.objects.create(tenant=self.tenant, name="Gebak")
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[self.cat.pk]),
            data=json.dumps({"name": "gebak"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_update_same_name_allowed(self) -> None:
        """Updating to the same name (own record) should succeed."""
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[self.cat.pk]),
            data=json.dumps({"name": "Brood"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)

    def test_update_404_for_nonexistent(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[99999]),
            data=json.dumps({"name": "X"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 404)


class CategoryDeleteApiTest(MadeFlowTestCase):
    """POST /recipes/api/categories/<pk>/delete/ — delete with blocking."""

    def setUp(self) -> None:
        super().setUp()
        self.cat = RecipeCategory.objects.create(tenant=self.tenant, name="Brood", color="#e74c3c")

    def test_delete_success_no_recipes(self) -> None:
        resp = self.client.post(reverse("recipes:api_category_delete", args=[self.cat.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(RecipeCategory.objects.filter(pk=self.cat.pk).exists())

    def test_delete_blocked_with_active_recipes(self) -> None:
        Recipe.objects.create(
            tenant=self.tenant, name="Volkoren", category=self.cat, is_active=True
        )
        resp = self.client.post(reverse("recipes:api_category_delete", args=[self.cat.pk]))
        self.assertEqual(resp.status_code, 409)
        data = json.loads(resp.content)
        self.assertEqual(data["recipe_count"], 1)
        self.assertTrue(RecipeCategory.objects.filter(pk=self.cat.pk).exists())

    def test_delete_allowed_with_only_archived_recipes(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Oud", category=self.cat, is_active=False)
        resp = self.client.post(reverse("recipes:api_category_delete", args=[self.cat.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(RecipeCategory.objects.filter(pk=self.cat.pk).exists())

    def test_delete_404_for_nonexistent(self) -> None:
        resp = self.client.post(reverse("recipes:api_category_delete", args=[99999]))
        self.assertEqual(resp.status_code, 404)


class CategoryListPageTest(MadeFlowTestCase):
    """GET /recipes/categorieen/ — redirect naar settings-tab."""

    def test_redirects_to_settings_tab(self) -> None:
        resp = self.client.get(reverse("recipes:category_list"))
        self.assertRedirects(
            resp,
            reverse("core:settings_tab", args=["receptcategorieen"]),
            fetch_redirect_response=False,
        )


@override_settings(ALLOWED_HOSTS=["*"])
class CategoryTenantIsolationTest(TwoTenantTestCase):
    """Categories must be tenant-isolated."""

    BO_HOST_A = f"backoffice.{TwoTenantTestCase.TENANT_DOMAIN}"
    BO_HOST_B = f"backoffice.{TwoTenantTestCase.OTHER_DOMAIN}"

    def setUp(self) -> None:
        super().setUp()
        self.cat_a = RecipeCategory.objects.create(tenant=self.tenant, name="Brood A", color="#aaa")
        self.cat_b = RecipeCategory.objects.create(
            tenant=self.other_tenant, name="Brood B", color="#bbb"
        )

    def test_list_only_own_tenant(self) -> None:
        resp = self.client.get(
            reverse("recipes:api_category_list"),
            HTTP_HOST=self.BO_HOST_A,
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        names = {c["name"] for c in data}
        self.assertIn("Brood A", names)
        self.assertNotIn("Brood B", names)

    def test_list_other_tenant(self) -> None:
        resp = self.other_client.get(
            reverse("recipes:api_category_list"),
            HTTP_HOST=self.BO_HOST_B,
        )
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        names = {c["name"] for c in data}
        self.assertIn("Brood B", names)
        self.assertNotIn("Brood A", names)

    def test_detail_blocked_cross_tenant(self) -> None:
        resp = self.client.get(
            reverse("recipes:api_category_detail", args=[self.cat_b.pk]),
            HTTP_HOST=self.BO_HOST_A,
        )
        self.assertEqual(resp.status_code, 404)

    def test_update_blocked_cross_tenant(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_update", args=[self.cat_b.pk]),
            data=json.dumps({"name": "Hacked"}),
            content_type="application/json",
            HTTP_HOST=self.BO_HOST_A,
        )
        self.assertEqual(resp.status_code, 404)

    def test_delete_blocked_cross_tenant(self) -> None:
        resp = self.client.post(
            reverse("recipes:api_category_delete", args=[self.cat_b.pk]),
            HTTP_HOST=self.BO_HOST_A,
        )
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(RecipeCategory.objects.filter(pk=self.cat_b.pk).exists())
