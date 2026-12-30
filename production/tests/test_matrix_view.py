"""Tests for the production matrix view.

Manual test checklist (client-side Alpine.js, not unit-testable):
[ ] Stock input veld bewerkbaar, alleen getallen >= 0
[ ] Na typen: 300ms debounce, dan AJAX POST naar /production/stock/save/
[ ] Groene toast "Opgeslagen" bij succesvolle save
[ ] Rode toast "Opslaan mislukt, probeer opnieuw" bij fout
[ ] Input krijgt rode rand bij mislukte save, verdwijnt bij opnieuw typen
[ ] Subtotaal (per product per dag) herberekend na wijziging
[ ] Categorie subtotaal herberekend na wijziging
[ ] Grand total herberekend na wijziging
[ ] Uitsluiten checkbox: rij krijgt doorstreping + opacity
[ ] Uitgesloten producten niet meegeteld in subtotalen en totalen
[ ] Print: inputs verborgen, waarden als tekst, checkboxes verborgen
[ ] Netwerk retry: bij timeout 2x retry na 2 sec
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient


class ProductionMatrixViewTests(TestCase):
    """Tests for the production_matrix view."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.tenant.production_lead_days = 0
        self.tenant.save()

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", display_order=1
        )
        self.recipe = Recipe.objects.create(name="Test recept", tenant=self.tenant)
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
            recipe=self.recipe,
        )
        self.product.categories.set([self.cat_brood])
        ProductPrice.objects.get_or_create(
            product=self.product,
            category=self.price_cat,
            defaults={"price": Decimal("6.50")},
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def _create_order(self, production_date: date, product: Product, qty: int) -> None:
        """Helper to create an order for a given date."""
        lines = [OrderLineInput(product_id=product.id, quantity=qty)]
        create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=production_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

    # --- Auth ---

    def test_requires_login(self) -> None:
        """Anonymous users are redirected to login."""
        self.client.logout()
        resp = self.client.get("/production/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_returns_200(self) -> None:
        """Logged-in user gets 200 with correct template."""
        resp = self.client.get("/production/")
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "production/matrix_v2.html")

    # --- Period: week (default) ---

    @patch("production.views.timezone")
    def test_default_period_is_week(self, mock_tz: MagicMock) -> None:
        """No params gives 7 days."""
        # Wednesday 2026-03-18
        mock_tz.localdate.return_value = date(2026, 3, 18)
        resp = self.client.get("/production/")
        ctx = resp.context
        self.assertEqual(ctx["period"], "week")
        days = ctx["production_ctx"].days
        self.assertEqual(len(days), 7)

    @patch("production.views.timezone")
    def test_week_starts_on_monday(self, mock_tz: MagicMock) -> None:
        """Week period starts on Monday."""
        mock_tz.localdate.return_value = date(2026, 3, 18)  # Wednesday
        resp = self.client.get("/production/?period=week")
        days = resp.context["production_ctx"].days
        self.assertEqual(days[0], date(2026, 3, 16))  # Monday
        self.assertEqual(days[0].weekday(), 0)  # 0 = Monday

    @patch("production.views.timezone")
    def test_week_ends_on_sunday(self, mock_tz: MagicMock) -> None:
        """Week period ends on Sunday."""
        mock_tz.localdate.return_value = date(2026, 3, 18)  # Wednesday
        resp = self.client.get("/production/?period=week")
        days = resp.context["production_ctx"].days
        self.assertEqual(days[-1], date(2026, 3, 22))  # Sunday
        self.assertEqual(days[-1].weekday(), 6)  # 6 = Sunday

    # --- Period: today ---

    @patch("production.views.timezone")
    def test_period_today_gives_one_day(self, mock_tz: MagicMock) -> None:
        """period=today gives exactly 1 day."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today
        resp = self.client.get("/production/?period=today")
        days = resp.context["production_ctx"].days
        self.assertEqual(len(days), 1)
        self.assertEqual(days[0], today)

    # --- Period: tomorrow ---

    @patch("production.views.timezone")
    def test_period_tomorrow_gives_one_day(self, mock_tz: MagicMock) -> None:
        """period=tomorrow gives exactly 1 day = tomorrow."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today
        resp = self.client.get("/production/?period=tomorrow")
        days = resp.context["production_ctx"].days
        self.assertEqual(len(days), 1)
        self.assertEqual(days[0], today + timedelta(days=1))

    # --- Period: custom ---

    def test_period_custom_with_valid_dates(self) -> None:
        """Custom range with valid dates works."""
        resp = self.client.get(
            "/production/?period=custom&start_date=2026-03-16&end_date=2026-03-18"
        )
        ctx = resp.context
        self.assertEqual(ctx["date_from"], date(2026, 3, 16))
        self.assertEqual(ctx["date_to"], date(2026, 3, 18))
        self.assertEqual(len(ctx["production_ctx"].days), 3)

    def test_period_custom_swaps_reversed_dates(self) -> None:
        """Reversed dates are swapped so start < end."""
        resp = self.client.get(
            "/production/?period=custom&start_date=2026-03-20&end_date=2026-03-16"
        )
        ctx = resp.context
        self.assertEqual(ctx["date_from"], date(2026, 3, 16))
        self.assertEqual(ctx["date_to"], date(2026, 3, 20))

    @patch("production.views.timezone")
    def test_invalid_custom_dates_fallback_to_today(self, mock_tz: MagicMock) -> None:
        """Invalid custom dates fall back to today."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today
        resp = self.client.get("/production/?period=custom&start_date=invalid&end_date=also-bad")
        ctx = resp.context
        self.assertEqual(ctx["period"], "today")
        self.assertEqual(ctx["date_from"], today)
        self.assertEqual(ctx["date_to"], today)

    @patch("production.views.timezone")
    def test_missing_custom_dates_fallback_to_today(self, mock_tz: MagicMock) -> None:
        """Missing custom date params fall back to today."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today
        resp = self.client.get("/production/?period=custom")
        ctx = resp.context
        self.assertEqual(ctx["period"], "today")
        self.assertEqual(ctx["date_from"], today)

    @patch("production.views.timezone")
    def test_unknown_period_defaults_to_week(self, mock_tz: MagicMock) -> None:
        """Unknown period value defaults to week."""
        mock_tz.localdate.return_value = date(2026, 3, 18)
        resp = self.client.get("/production/?period=banana")
        ctx = resp.context
        self.assertEqual(ctx["period"], "week")
        self.assertEqual(len(ctx["production_ctx"].days), 7)

    # --- Data presence ---

    def test_empty_matrix_still_has_data_with_active_products(self) -> None:
        """Date range without orders still shows active products (has_data=True)."""
        resp = self.client.get(
            "/production/?period=custom&start_date=2030-01-01&end_date=2030-01-07"
        )
        self.assertTrue(resp.context["has_data"])
        self.assertEqual(resp.context["production_ctx"].grand_total.total, 0)

    def test_matrix_with_data(self) -> None:
        """Matrix shows categories and products when data exists."""
        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 10)
        resp = self.client.get(
            f"/production/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        ctx = resp.context
        self.assertTrue(ctx["has_data"])
        categories = ctx["production_ctx"].categories
        self.assertEqual(len(categories), 1)
        self.assertEqual(categories[0].name, "Brood")
        self.assertEqual(len(categories[0].products), 1)
        self.assertEqual(categories[0].products[0].product_name, "Desembrood")

    # --- col_count ---

    @patch("production.views.timezone")
    def test_col_count_correct_for_week(self, mock_tz: MagicMock) -> None:
        """col_count for week = 7*3+5 = 26."""
        mock_tz.localdate.return_value = date(2026, 3, 18)
        resp = self.client.get("/production/?period=week")
        self.assertEqual(resp.context["col_count"], 26)

    @patch("production.views.timezone")
    def test_col_count_correct_for_today(self, mock_tz: MagicMock) -> None:
        """col_count for today = 1*3+5 = 8."""
        mock_tz.localdate.return_value = date(2026, 3, 18)
        resp = self.client.get("/production/?period=today")
        self.assertEqual(resp.context["col_count"], 8)

    # --- Regression: save endpoint ---

    def test_save_stock_endpoint_still_works(self) -> None:
        """Regression: save endpoint works unchanged after 3b."""
        resp = self.client.post(
            "/production/stock/save/",
            data=json.dumps(
                {
                    "product_id": self.product.id,
                    "production_date": "2026-03-16",
                    "quantity": 5,
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["success"])

    # --- Context: all_active_products ---

    def test_context_includes_all_active_products(self) -> None:
        """Context contains all_active_products list."""
        resp = self.client.get("/production/")
        self.assertIn("all_active_products", resp.context)

    def test_all_active_products_excludes_matrix_products(self) -> None:
        """Products already in the matrix are excluded from all_active_products."""
        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 5)
        resp = self.client.get(
            f"/production/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        product_ids = [p[0] for p in resp.context["all_active_products"]]
        self.assertNotIn(self.product.id, product_ids)

    # --- Recipe integration ---

    def test_matrix_view_with_recipes(self) -> None:
        """Product with a recipe gets recipe_data populated in context."""
        # Add ingredients to the recipe
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        self.recipe.final_weight = Decimal("500")
        self.recipe.save()
        self.product.weight_grams = 500
        self.product.save()

        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 10)
        resp = self.client.get(
            f"/production/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        ctx = resp.context
        production_ctx = ctx["production_ctx"]
        self.assertIsNotNone(production_ctx.recipe_data)
        product_data = production_ctx.categories[0].products[0]
        self.assertIsNotNone(product_data.recipe_data)

    def test_matrix_view_without_recipes(self) -> None:
        """Products without recipes have empty recipe totals."""
        # Remove recipe from product
        self.product.recipe = None
        self.product.save()

        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 10)
        resp = self.client.get(
            f"/production/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        ctx = resp.context
        production_ctx = ctx["production_ctx"]
        self.assertIsNotNone(production_ctx.recipe_data)
        self.assertEqual(production_ctx.recipe_data.ingredient_totals, {})

    @patch("production.views.timezone")
    def test_matrix_view_warnings_in_context(self, mock_tz: MagicMock) -> None:
        """Product with recipe but no weight_grams generates a warning."""
        mock_tz.localdate.return_value = date(2026, 3, 18)
        # Ensure product has recipe but no weight_grams
        self.recipe.final_weight = Decimal("500")
        self.recipe.save()
        self.product.weight_grams = None
        self.product.save()

        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 5)
        resp = self.client.get(
            f"/production/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        ctx = resp.context
        production_ctx = ctx["production_ctx"]
        self.assertGreater(len(production_ctx.warnings), 0)
        warning_messages = [w.message for w in production_ctx.warnings]
        self.assertTrue(any("stuksgewicht" in m for m in warning_messages))


class ProductionMatrixLegeBakkerijTests(MadeFlowTestCase):
    """Een bakkerij zonder producten: het script krijgt zijn gegevens toch mee (punt 52)."""

    def test_lege_bakkerij_krijgt_matrixgegevens_mee(self) -> None:
        """Zonder producten blijft de matrix weg, maar het script houdt een pad."""
        self.assertFalse(Product.objects.filter(tenant=self.tenant).exists())
        resp = self.client.get("/production/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["has_data"])
        self.assertContains(resp, 'id="matrix-data"')
        self.assertContains(resp, "window.__matrixData = JSON.parse(")
        self.assertContains(resp, 'id="recipe-urls-data"')
        self.assertContains(resp, 'id="recipe-names-data"')

    def test_lege_bakkerij_toont_geen_pdf_knoppen(self) -> None:
        """De pdf-knoppen blijven achter has_data staan."""
        resp = self.client.get("/production/")
        self.assertNotContains(resp, "/production/productielijst/pdf/")


class ProductielijstPdfViewTests(TestCase):
    """De productielijst-PDF met echte bestellingen, voor een dag en een periode."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.tenant.production_lead_days = 0
        self.tenant.save()

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood-pdf", display_order=1
        )
        self.recipe = Recipe.objects.create(
            name="PDF recept", tenant=self.tenant, final_weight=Decimal("500"), is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM-PDF",
            is_active=True,
            vat_category=self.vat,
            recipe=self.recipe,
            weight_grams=500,
        )
        self.product.categories.set([self.cat_brood])
        ProductPrice.objects.get_or_create(
            product=self.product,
            category=self.price_cat,
            defaults={"price": Decimal("6.50")},
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test PDF", email="pdf@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel PDF", type="shop", is_active=True
        )

        # Add recipe ingredients
        tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )

    def _create_order(self, production_date: date, product: Product, qty: int) -> None:
        """Helper to create an order for a given date."""
        lines = [OrderLineInput(product_id=product.id, quantity=qty)]
        create_order(
            customer=self.customer,
            lines=lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=production_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

    def test_pdf_single_day(self) -> None:
        """Single-day PDF returns 200 with PDF content type."""
        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 5)
        resp = self.client.get(
            f"/production/productielijst/pdf/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        # Opent in een tabblad (inline), de bestandsnaam blijft voor "Opslaan".
        self.assertEqual(
            resp["Content-Disposition"], 'inline; filename="productielijst-2026-03-16.pdf"'
        )

    def test_pdf_multi_day(self) -> None:
        """Multi-day PDF (3 days) returns 200."""
        for i in range(3):
            self._create_order(date(2026, 3, 16) + timedelta(days=i), self.product, 5)
        resp = self.client.get(
            "/production/productielijst/pdf/?period=custom&start_date=2026-03-16&end_date=2026-03-18"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(
            resp["Content-Disposition"],
            'inline; filename="productielijst-2026-03-16-2026-03-18.pdf"',
        )
        self.assertGreater(len(resp.content), 100)

    def test_pdf_without_recipes(self) -> None:
        """Een product zonder recept staat gewoon op de productielijst."""
        self.product.recipe = None
        self.product.save()
        test_date = date(2026, 3, 16)
        self._create_order(test_date, self.product, 5)
        resp = self.client.get(
            f"/production/productielijst/pdf/?period=custom&start_date={test_date}&end_date={test_date}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_pdf_empty_context(self) -> None:
        """PDF with no data returns 200 gracefully."""
        resp = self.client.get(
            "/production/productielijst/pdf/?period=custom&start_date=2030-01-01&end_date=2030-01-07"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")


class RecentStockDatesViewTests(TestCase):
    """Tests for the recent_stock_dates endpoint."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CRO001",
            is_active=True,
            vat_category=self.vat,
        )

    def test_requires_login(self) -> None:
        """Anonymous users are redirected to login."""
        self.client.logout()
        resp = self.client.get("/production/recent-stock-dates/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_returns_json(self) -> None:
        """Endpoint returns JSON with dates key."""
        resp = self.client.get("/production/recent-stock-dates/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("dates", data)
        self.assertIsInstance(data["dates"], list)

    @patch("production.views_qv.timezone")
    def test_returns_correct_dates_and_counts(self, mock_tz: MagicMock) -> None:
        """Endpoint returns dates with correct product counts."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today

        # Create stock entries on two dates
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 16),
            quantity=10,
        )
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 17),
            quantity=5,
        )

        resp = self.client.get("/production/recent-stock-dates/")
        data = resp.json()
        dates = {d["date"]: d["count"] for d in data["dates"]}
        self.assertIn("2026-03-16", dates)
        self.assertIn("2026-03-17", dates)
        self.assertEqual(dates["2026-03-16"], 1)
        self.assertEqual(dates["2026-03-17"], 1)

    @patch("production.views_qv.timezone")
    def test_excludes_old_dates(self, mock_tz: MagicMock) -> None:
        """Dates older than 14 days are excluded."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today

        # Create stock entry 20 days ago (outside window)
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 2, 26),
            quantity=10,
        )

        resp = self.client.get("/production/recent-stock-dates/")
        data = resp.json()
        self.assertEqual(len(data["dates"]), 0)

    @patch("production.views_qv.timezone")
    def test_ordered_newest_first(self, mock_tz: MagicMock) -> None:
        """Dates are ordered newest first."""
        today = date(2026, 3, 18)
        mock_tz.localdate.return_value = today

        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 15),
            quantity=5,
        )
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=date(2026, 3, 17),
            quantity=3,
        )

        resp = self.client.get("/production/recent-stock-dates/")
        data = resp.json()
        dates = [d["date"] for d in data["dates"]]
        self.assertEqual(dates[0], "2026-03-17")
        self.assertEqual(dates[1], "2026-03-15")
