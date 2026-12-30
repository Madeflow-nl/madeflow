"""GE-14 — Productie matrix v2: multi-day met recepten.

Golden example test: 3 dagen, 10 producten (3 categorieën), 5 met recept,
stock gekopieerd van een eerdere datum. Valideert de volledige matrix
context inclusief aantallen, subtotalen, grand totals en receptdata.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient


class GE14ProductionMatrixV2Tests(TestCase):
    """GE-14: Production matrix v2 — multi-day with recipes."""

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

        # 3 categories
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood-ge14", display_order=1
        )
        self.cat_gebak = ProductCategory.objects.create(
            tenant=self.tenant, name="Gebak", slug="gebak-ge14", display_order=2
        )
        self.cat_koek = ProductCategory.objects.create(
            tenant=self.tenant, name="Koeken", slug="koeken-ge14", display_order=3
        )

        # Shared recipe ingredients
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")

        # 10 products: 5 with recipe, 5 without
        self.products: list[Product] = []
        self.recipes: list[Recipe] = []
        product_defs: list[tuple[str, str, ProductCategory, bool]] = [
            # (name, sku, category, has_recipe)
            ("Desembrood", "GE14-01", self.cat_brood, True),
            ("Volkoren", "GE14-02", self.cat_brood, True),
            ("Pistolet", "GE14-03", self.cat_brood, False),
            ("Croissant", "GE14-04", self.cat_brood, False),
            ("Appeltaart", "GE14-05", self.cat_gebak, True),
            ("Vlaai", "GE14-06", self.cat_gebak, True),
            ("Slagroomtaart", "GE14-07", self.cat_gebak, False),
            ("Boterkoek", "GE14-08", self.cat_koek, True),
            ("Speculaas", "GE14-09", self.cat_koek, False),
            ("Stroopwafel", "GE14-10", self.cat_koek, False),
        ]

        for name, sku, cat, has_recipe in product_defs:
            recipe = None
            if has_recipe:
                recipe = Recipe.objects.create(
                    name=f"Recept {name}",
                    tenant=self.tenant,
                    final_weight=Decimal("500"),
                    is_active=True,
                )
                RecipeIngredient.objects.create(
                    recipe=recipe,
                    ingredient=self.tarwebloem,
                    percentage=Decimal("100"),
                    input_mode="pct",
                    is_flour=True,
                    display_order=0,
                )
                RecipeIngredient.objects.create(
                    recipe=recipe,
                    ingredient=self.water,
                    percentage=Decimal("65"),
                    input_mode="pct",
                    is_flour=False,
                    display_order=1,
                )
                self.recipes.append(recipe)

            product = Product.objects.create(
                tenant=self.tenant,
                name=name,
                sku=sku,
                is_active=True,
                vat_category=self.vat,
                recipe=recipe,
                weight_grams=500 if has_recipe else None,
            )
            product.categories.set([cat])
            ProductPrice.objects.get_or_create(
                product=product,
                category=self.price_cat,
                defaults={"price": Decimal("5.00")},
            )
            self.products.append(product)

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="GE14 Klant", email="ge14@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel GE14", type="shop", is_active=True
        )

        # 3 production days
        self.day1 = date(2026, 3, 16)  # Monday
        self.day2 = date(2026, 3, 17)  # Tuesday
        self.day3 = date(2026, 3, 18)  # Wednesday

        # Create orders across 3 days (varying quantities)
        order_plan: list[tuple[date, int, int]] = [
            # (date, product_index, qty)
            (self.day1, 0, 10),  # Desembrood
            (self.day1, 1, 5),  # Volkoren
            (self.day1, 4, 3),  # Appeltaart
            (self.day2, 0, 8),  # Desembrood
            (self.day2, 2, 12),  # Pistolet
            (self.day2, 5, 4),  # Vlaai
            (self.day2, 7, 6),  # Boterkoek
            (self.day3, 3, 15),  # Croissant
            (self.day3, 6, 2),  # Slagroomtaart
            (self.day3, 8, 7),  # Speculaas
            (self.day3, 9, 10),  # Stroopwafel
        ]
        for d, pidx, qty in order_plan:
            self._create_order(d, self.products[pidx], qty)

        # Stock from earlier date (simulates "copy from")
        source_date = self.day1 - timedelta(days=7)
        for i, product in enumerate(self.products[:5]):
            StockProduction.objects.create(
                tenant=self.tenant,
                product=product,
                production_date=source_date,
                quantity=(i + 1) * 2,
            )

        # Copy stock to day1 (direct DB, simulating copy action)
        for i, product in enumerate(self.products[:5]):
            StockProduction.objects.create(
                tenant=self.tenant,
                product=product,
                production_date=self.day1,
                quantity=(i + 1) * 2,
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

    def _get_matrix_response(self) -> Any:
        """Fetch matrix for 3-day custom range."""
        return self.client.get(
            f"/production/?period=custom" f"&start_date={self.day1}&end_date={self.day3}"
        )

    # --- Matrix loads without errors ---

    def test_matrix_loads_200(self) -> None:
        """Matrix v2 loads with status 200."""
        resp = self._get_matrix_response()
        self.assertEqual(resp.status_code, 200)

    def test_uses_v2_template(self) -> None:
        """Matrix uses v2 template by default."""
        resp = self._get_matrix_response()
        self.assertTemplateUsed(resp, "production/matrix_v2.html")

    def test_day_quickview_partial_rendered_for_panel_and_drawer(self) -> None:
        """De dag-quickview komt uit één partial, ge-include in desktop-paneel en drawer."""
        resp = self._get_matrix_response()
        self.assertTemplateUsed(resp, "production/partials/_day_quickview.html", count=2)
        self.assertEqual(resp.content.decode().count('<table class="pm-qv-table">'), 2)

    def _selected_day(self, dag: str) -> object:
        resp = self.client.get(
            f"/production/?period=custom&start_date={self.day1}&end_date={self.day3}&dag={dag}"
        )
        self.assertEqual(resp.status_code, 200)
        return resp.context["matrix_data"]["selectedDay"]

    def test_dag_binnen_het_bereik_opent_de_quickview(self) -> None:
        """De dagpijlen over de weekgrens: ?dag= in het bereik wordt de geselecteerde dag."""
        self.assertEqual(self._selected_day(str(self.day2)), self.day2.isoformat())

    def test_dag_buiten_het_bereik_geeft_geen_selectie(self) -> None:
        self.assertIsNone(self._selected_day(str(self.day3 + timedelta(days=1))))

    def test_rommel_als_dag_geeft_geen_selectie(self) -> None:
        self.assertIsNone(self._selected_day("2026-13-45"))
        self.assertIsNone(self._selected_day("1;DROP TABLE"))

    def test_zonder_dag_geen_selectie(self) -> None:
        resp = self._get_matrix_response()
        self.assertIsNone(resp.context["matrix_data"]["selectedDay"])

    def test_legacy_geeft_de_gewone_matrix(self) -> None:
        """R9e: ?legacy=1 geeft de gewone matrix (de oude is weg), geen 500."""
        resp = self.client.get(
            f"/production/?period=custom&legacy=1" f"&start_date={self.day1}&end_date={self.day3}"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "production/matrix_v2.html")

    # --- Context correctness ---

    def test_three_days_in_context(self) -> None:
        """Context contains exactly 3 production days."""
        resp = self._get_matrix_response()
        days = resp.context["production_ctx"].days
        self.assertEqual(len(days), 3)
        self.assertEqual(days[0], self.day1)
        self.assertEqual(days[2], self.day3)

    def test_three_categories_in_context(self) -> None:
        """Context contains 3 categories with correct product counts."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories
        self.assertEqual(len(categories), 3)
        cat_names = [c.name for c in categories]
        self.assertIn("Brood", cat_names)
        self.assertIn("Gebak", cat_names)
        self.assertIn("Koeken", cat_names)

    def test_ten_products_across_categories(self) -> None:
        """All 10 products present across categories."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories
        total_products = sum(len(c.products) for c in categories)
        self.assertEqual(total_products, 10)

    # --- Quantities per product per day ---

    def test_order_quantities_correct(self) -> None:
        """Bestelde aantallen per product per dag zijn correct."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        # Build product lookup: product_name -> ProductData
        products_by_name: dict[str, Any] = {}
        for cat in categories:
            for p in cat.products:
                products_by_name[p.product_name] = p

        # Day1: Desembrood 10 orders
        desem = products_by_name["Desembrood"]
        self.assertEqual(desem.per_day[self.day1].order_qty, 10)

        # Day2: Pistolet 12 orders
        pistolet = products_by_name["Pistolet"]
        self.assertEqual(pistolet.per_day[self.day2].order_qty, 12)

        # Day3: Croissant 15 orders
        croissant = products_by_name["Croissant"]
        self.assertEqual(croissant.per_day[self.day3].order_qty, 15)

    def test_stock_quantities_from_copy(self) -> None:
        """Stock aantallen (gekopieerd) zijn correct op day1."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        products_by_name: dict[str, Any] = {}
        for cat in categories:
            for p in cat.products:
                products_by_name[p.product_name] = p

        # First 5 products have stock on day1: (i+1)*2
        desem = products_by_name["Desembrood"]
        self.assertEqual(desem.per_day[self.day1].stock_qty, 2)

        volkoren = products_by_name["Volkoren"]
        self.assertEqual(volkoren.per_day[self.day1].stock_qty, 4)

        appeltaart = products_by_name["Appeltaart"]
        self.assertEqual(appeltaart.per_day[self.day1].stock_qty, 10)

    # --- Totals ---

    def test_order_plus_stock_equals_total(self) -> None:
        """Besteld + voorraad = totaal voor alle producten op alle dagen."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        for cat in categories:
            for product in cat.products:
                for day in [self.day1, self.day2, self.day3]:
                    dq = product.per_day[day]
                    self.assertEqual(
                        dq.order_qty + dq.stock_qty,
                        dq.total,
                        f"{product.product_name} on {day}: "
                        f"{dq.order_qty} + {dq.stock_qty} != {dq.total}",
                    )

    def test_category_subtotals_correct(self) -> None:
        """Categorie subtotalen = som van product totalen."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        for cat in categories:
            for day in [self.day1, self.day2, self.day3]:
                expected_total = sum(p.per_day[day].total for p in cat.products)
                self.assertEqual(
                    cat.day_totals[day].total,
                    expected_total,
                    f"Category {cat.name} on {day}: subtotal mismatch",
                )

    def test_grand_totals_correct(self) -> None:
        """Grand totals = som van alle categorie subtotalen."""
        resp = self._get_matrix_response()
        ctx = resp.context["production_ctx"]

        for day in [self.day1, self.day2, self.day3]:
            expected = sum(cat.day_totals[day].total for cat in ctx.categories)
            self.assertEqual(
                ctx.day_totals[day].total,
                expected,
                f"Grand total on {day}: mismatch",
            )

    # --- Recipe data ---

    def test_products_with_recipe_have_recipe_data(self) -> None:
        """Producten met recept hebben recipe_data met receptnaam."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        recipe_products = []
        for cat in categories:
            for p in cat.products:
                if p.has_recipe:
                    recipe_products.append(p)

        self.assertEqual(len(recipe_products), 5)
        for p in recipe_products:
            self.assertIsNotNone(
                p.recipe_data,
                f"{p.product_name} should have recipe_data",
            )
            self.assertTrue(
                p.recipe_data.recipe_name.startswith("Recept "),
                f"{p.product_name}: unexpected recipe name '{p.recipe_data.recipe_name}'",
            )

    def test_products_without_recipe_no_recipe_data(self) -> None:
        """Producten zonder recept hebben geen recipe_data."""
        resp = self._get_matrix_response()
        categories = resp.context["production_ctx"].categories

        no_recipe_products = []
        for cat in categories:
            for p in cat.products:
                if not p.has_recipe:
                    no_recipe_products.append(p)

        self.assertEqual(len(no_recipe_products), 5)
        for p in no_recipe_products:
            self.assertIsNone(
                p.recipe_data,
                f"{p.product_name} should not have recipe_data",
            )

    # --- V2-specific context ---

    def test_days_columns_in_context(self) -> None:
        """V2 context includes days_columns for day-card rendering."""
        resp = self._get_matrix_response()
        self.assertIn("days_columns", resp.context)
        self.assertEqual(len(resp.context["days_columns"]), 3)

    def test_matrix_json_in_context(self) -> None:
        """V2 context includes matrix_data for Alpine.js data."""
        resp = self._get_matrix_response()
        self.assertIn("matrix_data", resp.context)
        data = resp.context["matrix_data"]
        self.assertEqual(len(data["days"]), 3)
        self.assertIn("stockData", data)
        self.assertIn("orderData", data)
        self.assertIn("catProducts", data)

    def test_recipe_urls_json_in_context(self) -> None:
        """V2 context includes recipe_urls_data for recipe links."""
        resp = self._get_matrix_response()
        self.assertIn("recipe_urls_data", resp.context)
        urls = resp.context["recipe_urls_data"]
        # 5 products with recipes should have URLs
        self.assertEqual(len(urls), 5)
        for url in urls.values():
            self.assertRegex(url, r"/recipes/\d+/$")

    def test_recipe_names_json_in_context(self) -> None:
        """V2 context includes recipe_names_data."""
        resp = self._get_matrix_response()
        self.assertIn("recipe_names_data", resp.context)
        names = resp.context["recipe_names_data"]
        self.assertEqual(len(names), 5)
        for name in names.values():
            self.assertTrue(name.startswith("Recept "))
