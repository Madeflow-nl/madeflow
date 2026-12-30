"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
)


class CategoryEndpointTest(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.retail_category = PriceCategory.objects.get(slug="retail")
        self.category = ProductCategory.objects.create(
            name="Brood", slug="brood", is_active=True, show_in_webshop=True, tenant=self.tenant
        )
        # Een categorie verschijnt alleen als die minstens 1 product heeft met een
        # beschikbare prijs in de prijscategorie van de bezoeker (hier: retail).
        self.product = self._priced_product("Croissant", self.category)

    def _priced_product(self, name: str, category: ProductCategory) -> Product:
        """Maak een actief product met een beschikbare retail-prijs in ``category``."""
        product = Product.objects.create(name=name, is_active=True, tenant=self.tenant)
        product.categories.add(category)
        ProductPrice.objects.create(
            product=product, category=self.retail_category, price=Decimal("2.50")
        )
        return product

    def test_categories_returns_200(self) -> None:
        response = self.client.get("/api/categories/")
        self.assertEqual(response.status_code, 200)

    def test_show_in_webshop_true_appears(self) -> None:
        """Category with show_in_webshop=True and active products appears."""
        response = self.client.get("/api/categories/")
        category_ids = [c["id"] for c in response.json()["categories"]]
        self.assertIn(self.category.id, category_ids)

    def test_show_in_webshop_false_hidden(self) -> None:
        """Category with show_in_webshop=False does NOT appear."""
        hidden = ProductCategory.objects.create(
            name="Hidden", slug="hidden", is_active=True, show_in_webshop=False, tenant=self.tenant
        )
        p = Product.objects.create(name="HiddenProd", is_active=True, tenant=self.tenant)
        p.categories.add(hidden)
        response = self.client.get("/api/categories/")
        category_ids = [c["id"] for c in response.json()["categories"]]
        self.assertNotIn(hidden.id, category_ids)

    def test_webshop_true_pos_false_still_appears(self) -> None:
        """show_in_webshop=True, show_in_pos=False → appears in webshop API (fields are independent)."""
        webshop_only = ProductCategory.objects.create(
            name="WebOnly",
            slug="webonly",
            is_active=True,
            show_in_webshop=True,
            show_in_pos=False,
            tenant=self.tenant,
        )
        self._priced_product("WebProd", webshop_only)
        response = self.client.get("/api/categories/")
        category_ids = [c["id"] for c in response.json()["categories"]]
        self.assertIn(webshop_only.id, category_ids)

    def test_webshop_true_no_active_products_hidden(self) -> None:
        """show_in_webshop=True but no active products → hidden (existing filter works)."""
        empty = ProductCategory.objects.create(
            name="Empty", slug="empty", is_active=True, show_in_webshop=True, tenant=self.tenant
        )
        response = self.client.get("/api/categories/")
        category_ids = [c["id"] for c in response.json()["categories"]]
        self.assertNotIn(empty.id, category_ids)

    def test_category_without_retail_priced_products_hidden(self) -> None:
        """Regressie: een categorie met actieve producten die GEEN beschikbare retail-prijs
        hebben (zoals een b2b-categorie) verschijnt niet voor een retail-bezoeker; met een
        beschikbare retail-prijs verschijnt dezelfde categorie wel."""
        cat = ProductCategory.objects.create(
            name="Groothandel",
            slug="groothandel",
            is_active=True,
            show_in_webshop=True,
            tenant=self.tenant,
        )
        # Actief product, maar zonder retail-prijs (b2b-only vanuit retail-oogpunt).
        p = Product.objects.create(name="Kratbrood", is_active=True, tenant=self.tenant)
        p.categories.add(cat)
        ids = [c["id"] for c in self.client.get("/api/categories/").json()["categories"]]
        self.assertNotIn(cat.id, ids)
        # Met een beschikbare retail-prijs verschijnt dezelfde categorie wel.
        ProductPrice.objects.create(product=p, category=self.retail_category, price=Decimal("1.20"))
        ids = [c["id"] for c in self.client.get("/api/categories/").json()["categories"]]
        self.assertIn(cat.id, ids)

    def test_inactive_category_hidden(self) -> None:
        """Inactive category with show_in_webshop=True is still hidden."""
        inactive = ProductCategory.objects.create(
            name="Inactive",
            slug="inactive",
            is_active=False,
            show_in_webshop=True,
            tenant=self.tenant,
        )
        p = Product.objects.create(name="InactiveProd", is_active=True, tenant=self.tenant)
        p.categories.add(inactive)
        response = self.client.get("/api/categories/")
        category_ids = [c["id"] for c in response.json()["categories"]]
        self.assertNotIn(inactive.id, category_ids)

    def test_response_is_envelope(self) -> None:
        """Respons is een envelope {categories, alles_order}, geen platte lijst."""
        body = self.client.get("/api/categories/").json()
        self.assertIn("categories", body)
        self.assertIn("alles_order", body)
        self.assertIsInstance(body["categories"], list)

    def test_serializer_exposes_display_order(self) -> None:
        """Elke categorie in de respons draagt display_order (voor de webshop-sortering)."""
        cats = self.client.get("/api/categories/").json()["categories"]
        self.assertTrue(cats)
        self.assertIn("display_order", cats[0])

    def test_alles_order_default_zero(self) -> None:
        """Backward-compat: geen positie gezet -> alles_order 0 (Alles eerst)."""
        self.assertEqual(self.client.get("/api/categories/").json()["alles_order"], 0)

    def test_alles_order_reflects_tenant_value(self) -> None:
        """Een gezette webshop_alles_order komt terug in de respons."""
        self.tenant.webshop_alles_order = 3
        self.tenant.save(update_fields=["webshop_alles_order"])
        self.assertEqual(self.client.get("/api/categories/").json()["alles_order"], 3)

    def test_query_budget_constant(self) -> None:
        """De Alles-positie/display_order voegen geen query toe: zelfde aantal bij meer categorieën (geen N+1)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        # Warm-up: de eerste request bouwt eenmalig caches (tenant-routing e.d.);
        # meet daarna twee steady-state requests zodat alleen het N+1-effect telt.
        self.client.get("/api/categories/")
        with CaptureQueriesContext(connection) as small:
            self.client.get("/api/categories/")

        for name in ("Gebak", "Koek", "Vlaai"):
            cat = ProductCategory.objects.create(
                name=name,
                slug=name.lower(),
                is_active=True,
                show_in_webshop=True,
                tenant=self.tenant,
            )
            p = Product.objects.create(name=name + "Prod", is_active=True, tenant=self.tenant)
            p.categories.add(cat)
        with CaptureQueriesContext(connection) as large:
            self.client.get("/api/categories/")

        self.assertEqual(len(small.captured_queries), len(large.captured_queries))


class ContentGridRenderTest(TestCase):
    """Render-guard: de webshop-tab-partial rendert zonder fout (Alles data-gestuurd)."""

    def test_content_grid_renders(self) -> None:
        from django.template.loader import render_to_string

        html = render_to_string("webshop/products/_content_grid.html")
        # De Alles-tab wordt nu via tabItems() data-gestuurd geplaatst, niet meer
        # hardcoded vóór de categorie-loop.
        self.assertIn("tabItems()", html)
        self.assertIn('class="tab"', html)
