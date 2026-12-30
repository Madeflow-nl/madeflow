"""Tests for ProductCategory CRUD API endpoints."""

from __future__ import annotations

import json
from typing import Any

from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import Product, ProductCategory
from products.services import CategoryReorderError, reorder_categories_with_alles


class CategoryApiTestCase(MadeFlowTestCase):
    """Base class with helpers for category API tests."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_a = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", display_order=0
        )
        self.cat_b = ProductCategory.objects.create(
            tenant=self.tenant, name="Gebak", display_order=1
        )

    def _get(self, url: str) -> Any:
        return self.client.get(url)

    def _post(self, url: str, data: dict[str, Any]) -> Any:
        return self.client.post(url, json.dumps(data), content_type="application/json")

    def _patch(self, url: str, data: dict[str, Any]) -> Any:
        return self.client.patch(url, json.dumps(data), content_type="application/json")

    def _delete(self, url: str) -> Any:
        return self.client.delete(url)


class CategoryListTests(CategoryApiTestCase):
    """Tests for GET /products/api/categories/."""

    def test_list_returns_own_tenant_categories(self) -> None:
        """Only categories belonging to request.tenant are returned."""
        other_tenant = Tenant.objects.create(name="Andere Bakkerij", slug="andere")
        ProductCategory.objects.create(tenant=other_tenant, name="Taart")

        resp = self._get("/products/api/categories/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["categories"]
        names = {c["name"] for c in data}
        self.assertIn("Brood", names)
        self.assertIn("Gebak", names)
        self.assertNotIn("Taart", names)

    def test_list_ordered_by_display_order(self) -> None:
        """Categories are sorted by display_order, then name."""
        resp = self._get("/products/api/categories/")
        data = resp.json()["categories"]
        self.assertEqual(data[0]["name"], "Brood")
        self.assertEqual(data[1]["name"], "Gebak")

    def test_list_includes_product_count(self) -> None:
        """Each category includes an accurate product_count."""
        product = Product.objects.create(tenant=self.tenant, name="Volkoren")
        product.categories.add(self.cat_a)

        resp = self._get("/products/api/categories/")
        data = resp.json()["categories"]
        by_name = {c["name"]: c for c in data}
        self.assertEqual(by_name["Brood"]["product_count"], 1)
        self.assertEqual(by_name["Gebak"]["product_count"], 0)

    def test_list_includes_alles_order_default_zero(self) -> None:
        """De envelope bevat de Alles-tab-positie; default 0 (Alles eerst)."""
        resp = self._get("/products/api/categories/")
        self.assertEqual(resp.json()["alles_order"], 0)

    def test_list_reflects_set_alles_order(self) -> None:
        """Een gezette webshop_alles_order komt terug in de respons."""
        self.tenant.webshop_alles_order = 2
        self.tenant.save(update_fields=["webshop_alles_order"])
        resp = self._get("/products/api/categories/")
        self.assertEqual(resp.json()["alles_order"], 2)


class CategoryCreateTests(CategoryApiTestCase):
    """Tests for POST /products/api/categories/create/."""

    def test_create_basic(self) -> None:
        """Name is required; slug and display_order are auto-generated."""
        resp = self._post("/products/api/categories/create/", {"name": "Koek"})
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["name"], "Koek")
        self.assertEqual(data["slug"], "koek")
        self.assertEqual(data["display_order"], 2)  # max(0,1) + 1

    def test_create_name_required(self) -> None:
        """Empty name returns 400."""
        resp = self._post("/products/api/categories/create/", {"name": ""})
        self.assertEqual(resp.status_code, 400)

    def test_create_duplicate_slug_gets_suffix(self) -> None:
        """Duplicate slug within tenant gets a -2 suffix."""
        resp = self._post("/products/api/categories/create/", {"name": "Brood"})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["slug"], "brood-2")

    def test_create_optional_fields(self) -> None:
        """Optional fields are stored correctly."""
        resp = self._post(
            "/products/api/categories/create/",
            {
                "name": "Luxe",
                "is_active": False,
                "show_in_pos": True,
                "ledger_category": "8400",
            },
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertFalse(data["is_active"])
        self.assertTrue(data["show_in_pos"])
        self.assertEqual(data["ledger_category"], "8400")


class CategoryUpdateTests(CategoryApiTestCase):
    """Tests for PATCH /products/api/categories/<id>/."""

    def test_update_name(self) -> None:
        """Name can be updated; slug stays stable."""
        original_slug = self.cat_a.slug
        resp = self._patch(
            f"/products/api/categories/{self.cat_a.pk}/",
            {"name": "Broodjes"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["name"], "Broodjes")
        self.assertEqual(data["slug"], original_slug)

    def test_update_zoektekst(self) -> None:
        """De zin voor het zoekresultaat is te zetten, te legen en hooguit 200 tekens."""
        url = f"/products/api/categories/{self.cat_a.pk}/"
        resp = self._patch(url, {"zoektekst": "Het meel waar wij zelf mee bakken."})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["zoektekst"], "Het meel waar wij zelf mee bakken.")
        self.cat_a.refresh_from_db()
        self.assertEqual(self.cat_a.zoektekst, "Het meel waar wij zelf mee bakken.")
        self.assertEqual(self._patch(url, {"zoektekst": "x" * 201}).status_code, 400)
        self.assertEqual(self._patch(url, {"zoektekst": ""}).json()["zoektekst"], "")

    def test_update_other_tenant_404(self) -> None:
        """Updating a category from another tenant returns 404."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander")
        other_cat = ProductCategory.objects.create(tenant=other_tenant, name="Extern")

        resp = self._patch(
            f"/products/api/categories/{other_cat.pk}/",
            {"name": "Hacked"},
        )
        self.assertEqual(resp.status_code, 404)

    def test_update_partial_fields(self) -> None:
        """PATCH only updates provided fields."""
        resp = self._patch(
            f"/products/api/categories/{self.cat_a.pk}/",
            {"is_active": False},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["is_active"])
        # Name should be unchanged
        self.cat_a.refresh_from_db()
        self.assertEqual(self.cat_a.name, "Brood")

    def test_update_hide_products_from_ophaalpunt(self) -> None:
        """De ophaalpunt-vlag gaat door de PATCH en raakt de webshop-vlag niet."""
        resp = self._patch(
            f"/products/api/categories/{self.cat_a.pk}/",
            {"hide_products_from_ophaalpunt": True},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["hide_products_from_ophaalpunt"])
        self.cat_a.refresh_from_db()
        self.assertTrue(self.cat_a.hide_products_from_ophaalpunt)
        self.assertFalse(self.cat_a.hide_products_from_webshop)


class CategoryDeleteTests(CategoryApiTestCase):
    """Tests for DELETE /products/api/categories/<id>/delete/."""

    def test_delete_empty_category(self) -> None:
        """Empty category can be deleted (204)."""
        resp = self._delete(f"/products/api/categories/{self.cat_b.pk}/delete/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(ProductCategory.objects.filter(pk=self.cat_b.pk).exists())

    def test_delete_category_with_products_409(self) -> None:
        """Category with products returns 409."""
        product = Product.objects.create(tenant=self.tenant, name="Croissant")
        product.categories.add(self.cat_a)

        resp = self._delete(f"/products/api/categories/{self.cat_a.pk}/delete/")
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(ProductCategory.objects.filter(pk=self.cat_a.pk).exists())

    def test_delete_other_tenant_404(self) -> None:
        """Deleting a category from another tenant returns 404."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander2")
        other_cat = ProductCategory.objects.create(tenant=other_tenant, name="Extern")

        resp = self._delete(f"/products/api/categories/{other_cat.pk}/delete/")
        self.assertEqual(resp.status_code, 404)


class CategoryReorderTests(CategoryApiTestCase):
    """Tests for POST /products/api/categories/reorder/."""

    def test_reorder_correct(self) -> None:
        """Reorder updates display_order based on position in list."""
        resp = self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_b.pk, self.cat_a.pk]},
        )
        self.assertEqual(resp.status_code, 200)
        self.cat_a.refresh_from_db()
        self.cat_b.refresh_from_db()
        self.assertEqual(self.cat_b.display_order, 0)
        self.assertEqual(self.cat_a.display_order, 1)

    def test_reorder_other_tenant_ids_rejected(self) -> None:
        """IDs from another tenant are rejected with 400."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander3")
        other_cat = ProductCategory.objects.create(tenant=other_tenant, name="Extern")

        resp = self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_a.pk, other_cat.pk]},
        )
        self.assertEqual(resp.status_code, 400)

    def test_reorder_other_tenant_ids_no_mutation(self) -> None:
        """Een geweigerde reorder muteert niets (display_order ongewijzigd)."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander4")
        other_cat = ProductCategory.objects.create(tenant=other_tenant, name="Extern")

        self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_b.pk, other_cat.pk, self.cat_a.pk]},
        )
        self.cat_a.refresh_from_db()
        self.cat_b.refresh_from_db()
        self.assertEqual(self.cat_a.display_order, 0)
        self.assertEqual(self.cat_b.display_order, 1)

    def test_reorder_with_all_token_sets_alles_order(self) -> None:
        """De all-token-positie gaat naar webshop_alles_order; categorieën op gedeelde schaal."""
        resp = self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_b.pk, "all", self.cat_a.pk]},
        )
        self.assertEqual(resp.status_code, 200)
        self.cat_a.refresh_from_db()
        self.cat_b.refresh_from_db()
        self.tenant.refresh_from_db()
        self.assertEqual(self.cat_b.display_order, 0)
        self.assertEqual(self.tenant.webshop_alles_order, 1)
        self.assertEqual(self.cat_a.display_order, 2)

    def test_reorder_without_all_token_leaves_alles_order(self) -> None:
        """Zonder all-token blijft webshop_alles_order staan (geen stille reset)."""
        self.tenant.webshop_alles_order = 5
        self.tenant.save(update_fields=["webshop_alles_order"])

        resp = self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_b.pk, self.cat_a.pk]},
        )
        self.assertEqual(resp.status_code, 200)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.webshop_alles_order, 5)

    def test_reorder_double_all_token_rejected(self) -> None:
        """Twee all-tokens -> serializer invalid -> 400."""
        resp = self._post(
            "/products/api/categories/reorder/",
            {"order": [self.cat_b.pk, "all", "all"]},
        )
        self.assertEqual(resp.status_code, 400)

    def test_reorder_query_budget_constant(self) -> None:
        """Het schrijfpad is O(1) in queries: meer categorieën -> zelfde aantal queries (geen N+1)."""
        small_order: list[int | str] = [self.cat_b.pk, "all", self.cat_a.pk]
        with CaptureQueriesContext(connection) as small:
            reorder_categories_with_alles(self.tenant, small_order)

        cat_c = ProductCategory.objects.create(tenant=self.tenant, name="Koek", display_order=2)
        cat_d = ProductCategory.objects.create(tenant=self.tenant, name="Vlaai", display_order=3)
        large_order: list[int | str] = [self.cat_b.pk, cat_c.pk, "all", cat_d.pk, self.cat_a.pk]
        with CaptureQueriesContext(connection) as large:
            reorder_categories_with_alles(self.tenant, large_order)

        self.assertEqual(len(small.captured_queries), len(large.captured_queries))

    def test_service_rejects_foreign_tenant_id(self) -> None:
        """Service direct met vreemd-tenant id -> CategoryReorderError, geen save (ADR-0002 regel 2)."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander5")
        other_cat = ProductCategory.objects.create(tenant=other_tenant, name="Extern")
        with self.assertRaises(CategoryReorderError):
            reorder_categories_with_alles(self.tenant, [self.cat_a.pk, other_cat.pk])

    def test_service_rejects_double_all_token(self) -> None:
        """Service direct met twee all-tokens -> CategoryReorderError."""
        with self.assertRaises(CategoryReorderError):
            reorder_categories_with_alles(self.tenant, ["all", self.cat_a.pk, "all"])


class CategoryAuthTests(MadeFlowTestCase):
    """Tests that all endpoints require backoffice login."""

    def test_anonymous_redirected(self) -> None:
        """Anonymous user is redirected to login on all endpoints."""
        anon = Client()
        urls = [
            "/products/api/categories/",
            "/products/api/categories/create/",
            "/products/api/categories/1/",
            "/products/api/categories/1/delete/",
            "/products/api/categories/reorder/",
        ]
        for url in urls:
            resp = anon.get(url)
            self.assertEqual(resp.status_code, 302, msg=f"Expected redirect for {url}")
            self.assertIn("/login/", resp.url)  # type: ignore[attr-defined]
