"""Tests for get_production_context multi-day bulk service."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.dataclasses import DayQuantities, ProductData, ProductionContext, TotalData
from production.models import StockProduction
from production.services import get_production_context
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from recipes.models import Recipe


class ProductionContextTestCase(TestCase):
    """Base test case with shared fixtures for production context tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.production_lead_days = 0
        self.tenant.save()

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="btw-laag",
            defaults={"name": "BTW Laag", "rate": Decimal("0.0900")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]

        # Categories
        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", display_order=1
        )
        self.cat_gebak = ProductCategory.objects.create(
            tenant=self.tenant, name="Gebak", slug="gebak", display_order=2
        )

        # Recipe for testing has_recipe
        self.recipe = Recipe.objects.create(name="Desembrood recept", tenant=self.tenant)

        # Products
        self.desembrood = self._create_product(
            "Desembrood",
            "DSM001",
            categories=[self.cat_brood],
            recipe=self.recipe,
            weight_grams=800,
        )
        self.croissant = self._create_product("Croissant", "CRO001", categories=[self.cat_gebak])
        self.baguette = self._create_product(
            "Baguette", "BAG001", categories=[self.cat_brood], weight_grams=350
        )

        # Customer and location for order creation
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Testklant", email="test@bakker.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

        # Date range: 3 days
        self.day1 = date(2026, 3, 16)  # Monday
        self.day2 = date(2026, 3, 17)  # Tuesday
        self.day3 = date(2026, 3, 18)  # Wednesday

    def _create_product(
        self,
        name: str,
        sku: str,
        categories: list[ProductCategory] | None = None,
        recipe: Recipe | None = None,
        weight_grams: int | None = None,
    ) -> Product:
        """Create a product with price and optional categories/recipe."""
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=sku,
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=weight_grams,
        )
        if categories:
            product.categories.set(categories)
        ProductPrice.objects.create(product=product, category=self.price_cat, price=Decimal("5.00"))
        return product

    def _create_order(self, production_date: date, lines: list[tuple[Product, int]]) -> None:
        """Create an order with given product/quantity pairs on a production date."""
        order_lines = [OrderLineInput(product_id=p.id, quantity=q) for p, q in lines]
        create_order(
            customer=self.customer,
            lines=order_lines,
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=production_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

    def _create_stock(self, product: Product, production_date: date, quantity: int) -> None:
        """Create a stock production entry."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product,
            production_date=production_date,
            quantity=quantity,
        )


class TestMultiDayGrouping(ProductionContextTestCase):
    """Test multi-day production context with multiple products and categories."""

    def test_three_days_multiple_products_correct_grouping(self) -> None:
        """Products are grouped by category with correct per-day quantities."""
        self._create_order(self.day1, [(self.desembrood, 10), (self.croissant, 20)])
        self._create_order(self.day2, [(self.desembrood, 5)])
        self._create_order(self.day3, [(self.baguette, 8), (self.croissant, 15)])
        self._create_stock(self.desembrood, self.day1, 3)

        ctx = get_production_context(self.tenant, self.day1, self.day3)

        # 3 days in range
        self.assertEqual(len(ctx.days), 3)
        self.assertEqual(ctx.days, [self.day1, self.day2, self.day3])

        # 2 categories: Brood and Gebak
        self.assertEqual(len(ctx.categories), 2)
        cat_names = [c.name for c in ctx.categories]
        self.assertEqual(cat_names, ["Brood", "Gebak"])

        # Brood category has Baguette and Desembrood (alphabetical)
        brood = ctx.categories[0]
        self.assertEqual(len(brood.products), 2)
        self.assertEqual(brood.products[0].product_name, "Baguette")
        self.assertEqual(brood.products[1].product_name, "Desembrood")

        # Desembrood day1: order=10, stock=3
        desem = brood.products[1]
        self.assertEqual(desem.per_day[self.day1].order_qty, 10)
        self.assertEqual(desem.per_day[self.day1].stock_qty, 3)
        self.assertEqual(desem.per_day[self.day1].total, 13)

        # Desembrood grand total: order=15, stock=3
        self.assertEqual(desem.grand_total.order, 15)
        self.assertEqual(desem.grand_total.stock, 3)
        self.assertEqual(desem.grand_total.total, 18)

        # Overall grand total
        # Orders: 10+20+5+8+15 = 58, Stock: 3
        self.assertEqual(ctx.grand_total.order, 58)
        self.assertEqual(ctx.grand_total.stock, 3)
        self.assertEqual(ctx.grand_total.total, 61)


class TestOverigCategory(ProductionContextTestCase):
    """Test products without a category land in 'Overig'."""

    def test_product_without_category_in_overig(self) -> None:
        """Product with no categories is placed in 'Overig'."""
        no_cat_product = self._create_product("Zonnebrood", "ZON001")

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        cat_names = [c.name for c in ctx.categories]
        self.assertIn("Overig", cat_names)
        overig = next(c for c in ctx.categories if c.name == "Overig")
        overig_names = [p.product_name for p in overig.products]
        self.assertIn("Zonnebrood", overig_names)

    def test_overig_always_last(self) -> None:
        """'Overig' category is always sorted last, even with low display_order."""
        self._create_product("Zonnebrood", "ZON001")

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        self.assertEqual(ctx.categories[-1].name, "Overig")


class TestProductSorting(ProductionContextTestCase):
    """Test alphabetical product sorting within categories."""

    def test_products_sorted_alphabetically(self) -> None:
        """Products within a category are sorted by name."""
        # Baguette and Desembrood are both in Brood category
        self._create_order(self.day1, [(self.desembrood, 5), (self.baguette, 3)])

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        brood = ctx.categories[0]
        self.assertEqual(brood.products[0].product_name, "Baguette")
        self.assertEqual(brood.products[1].product_name, "Desembrood")


class TestEmptyDay(ProductionContextTestCase):
    """Test that empty days are still included in the context."""

    def test_empty_day_in_days_list(self) -> None:
        """Day with no orders and no stock is still in days list."""
        # Only day1 has data, day2 and day3 are empty
        self._create_order(self.day1, [(self.desembrood, 5)])

        ctx = get_production_context(self.tenant, self.day1, self.day3)

        self.assertEqual(len(ctx.days), 3)
        self.assertIn(self.day2, ctx.days)
        self.assertIn(self.day3, ctx.days)

        # Empty days have zero totals
        self.assertEqual(ctx.day_totals[self.day2].total, 0)
        self.assertEqual(ctx.day_totals[self.day3].total, 0)

        # Product has DayQuantities for empty days too
        desem = ctx.categories[0].products[0]
        self.assertEqual(desem.per_day[self.day2].total, 0)


class TestProductDataSources(ProductionContextTestCase):
    """Test products with different data source combinations."""

    def _find_product(self, ctx: ProductionContext, product_name: str) -> ProductData:
        """Find a ProductData by name in the context."""
        for cat in ctx.categories:
            for p in cat.products:
                if p.product_name == product_name:
                    return p
        self.fail(f"Product '{product_name}' not found in context")

    def test_product_with_only_orders(self) -> None:
        """Product with orders but no stock appears with stock_qty=0."""
        self._create_order(self.day1, [(self.desembrood, 10)])

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        desem = self._find_product(ctx, "Desembrood")
        self.assertEqual(desem.per_day[self.day1].order_qty, 10)
        self.assertEqual(desem.per_day[self.day1].stock_qty, 0)
        self.assertEqual(desem.grand_total.order, 10)
        self.assertEqual(desem.grand_total.stock, 0)

    def test_product_with_only_stock(self) -> None:
        """Product with stock but no orders appears with order_qty=0."""
        self._create_stock(self.desembrood, self.day1, 15)

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        desem = self._find_product(ctx, "Desembrood")
        self.assertEqual(desem.per_day[self.day1].order_qty, 0)
        self.assertEqual(desem.per_day[self.day1].stock_qty, 15)
        self.assertEqual(desem.grand_total.order, 0)
        self.assertEqual(desem.grand_total.stock, 15)

    def test_product_with_both_orders_and_stock(self) -> None:
        """Product with both sources sums correctly."""
        self._create_order(self.day1, [(self.desembrood, 10)])
        self._create_stock(self.desembrood, self.day1, 5)

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        desem = self._find_product(ctx, "Desembrood")
        self.assertEqual(desem.per_day[self.day1].order_qty, 10)
        self.assertEqual(desem.per_day[self.day1].stock_qty, 5)
        self.assertEqual(desem.per_day[self.day1].total, 15)
        self.assertEqual(desem.grand_total.total, 15)


class TestAllActiveProductsShown(ProductionContextTestCase):
    """Test that all active products are shown, even without orders/stock."""

    def test_all_active_products_in_context(self) -> None:
        """All active products appear, even those without orders or stock."""
        self._create_order(self.day1, [(self.desembrood, 5)])

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        all_product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertIn("Desembrood", all_product_names)
        self.assertIn("Croissant", all_product_names)
        self.assertIn("Baguette", all_product_names)

    def test_empty_range_still_shows_all_products(self) -> None:
        """Empty date range (no orders, no stock) still shows all active products."""
        ctx = get_production_context(self.tenant, self.day1, self.day3)

        all_product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertIn("Desembrood", all_product_names)
        self.assertIn("Croissant", all_product_names)
        self.assertIn("Baguette", all_product_names)
        self.assertEqual(len(ctx.days), 3)
        self.assertEqual(ctx.grand_total.total, 0)
        for day in ctx.days:
            self.assertEqual(ctx.day_totals[day].total, 0)

    def test_inactive_product_excluded(self) -> None:
        """Inactive products are not included in context."""
        inactive = self._create_product("Inactief brood", "INA001", categories=[self.cat_brood])
        inactive.is_active = False
        inactive.save()

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        all_product_names = [p.product_name for cat in ctx.categories for p in cat.products]
        self.assertNotIn("Inactief brood", all_product_names)


class TestHasRecipe(ProductionContextTestCase):
    """Test has_recipe is correctly derived from recipe FK."""

    def _find_product(self, ctx: ProductionContext, product_name: str) -> ProductData:
        for cat in ctx.categories:
            for p in cat.products:
                if p.product_name == product_name:
                    return p
        self.fail(f"Product '{product_name}' not found in context")

    def test_has_recipe_true(self) -> None:
        """Product with recipe FK has has_recipe=True."""
        ctx = get_production_context(self.tenant, self.day1, self.day1)

        desem = self._find_product(ctx, "Desembrood")
        self.assertTrue(desem.has_recipe)

    def test_has_recipe_false(self) -> None:
        """Product without recipe FK has has_recipe=False."""
        ctx = get_production_context(self.tenant, self.day1, self.day1)

        croissant = self._find_product(ctx, "Croissant")
        self.assertFalse(croissant.has_recipe)


class TestPerformance(ProductionContextTestCase):
    """Test that get_production_context uses max 4 DB queries."""

    def test_max_four_queries(self) -> None:
        """Full context with data uses at most 4 DB queries."""
        self._create_order(self.day1, [(self.desembrood, 10), (self.croissant, 20)])
        self._create_order(self.day2, [(self.baguette, 5)])
        self._create_stock(self.desembrood, self.day1, 3)
        self._create_stock(self.croissant, self.day3, 7)

        with self.assertNumQueries(4):
            get_production_context(self.tenant, self.day1, self.day3)

    def test_empty_range_max_four_queries(self) -> None:
        """Empty range uses at most 4 DB queries (order + stock + products + prefetch)."""
        with self.assertNumQueries(4):
            get_production_context(self.tenant, self.day1, self.day3)

    def test_variant_met_inactieve_parent_houdt_categorie_en_vier_queries(self) -> None:
        self.desembrood.is_active = False
        self.desembrood.save(update_fields=["is_active"])
        variant = self._create_product("Desembrood 400g", "DSM400")
        variant.parent = self.desembrood
        variant.variant_name = "400g"
        variant.save(update_fields=["parent", "variant_name"])

        with self.assertNumQueries(4):
            context = get_production_context(self.tenant, self.day1, self.day3)

        brood = next(category for category in context.categories if category.name == "Brood")
        self.assertIn(variant.pk, [product.product_id for product in brood.products])


class TestSharedOrderScopeCharacterization(ProductionContextTestCase):
    """De gedeelde OrderLine-scope verandert de bestaande contextoutput niet."""

    def _product(self, ctx: ProductionContext, name: str) -> ProductData:
        for category in ctx.categories:
            for product in category.products:
                if product.product_name == name:
                    return product
        self.fail(f"Product '{name}' ontbreekt")

    def test_dagtotalen_en_productregels_behouden_order_en_voorraad(self) -> None:
        self._create_order(self.day1, [(self.desembrood, 10), (self.croissant, 4)])
        self._create_order(self.day2, [(self.desembrood, 3)])
        self._create_stock(self.desembrood, self.day1, 2)
        self._create_stock(self.croissant, self.day2, 7)

        ctx = get_production_context(self.tenant, self.day1, self.day3)

        self.assertEqual(ctx.day_totals[self.day1], TotalData(order=14, stock=2, total=16))
        self.assertEqual(ctx.day_totals[self.day2], TotalData(order=3, stock=7, total=10))
        self.assertEqual(ctx.day_totals[self.day3], TotalData())

        desem = self._product(ctx, "Desembrood")
        self.assertEqual(
            desem.per_day[self.day1], DayQuantities(order_qty=10, stock_qty=2, total=12)
        )
        self.assertEqual(desem.per_day[self.day2], DayQuantities(order_qty=3, stock_qty=0, total=3))

        croissant = self._product(ctx, "Croissant")
        self.assertEqual(
            croissant.per_day[self.day1],
            DayQuantities(order_qty=4, stock_qty=0, total=4),
        )
        self.assertEqual(
            croissant.per_day[self.day2],
            DayQuantities(order_qty=0, stock_qty=7, total=7),
        )

    def test_voorraad_zonder_order_blijft_zichtbaar(self) -> None:
        self._create_stock(self.baguette, self.day2, 11)

        ctx = get_production_context(self.tenant, self.day1, self.day3)

        baguette = self._product(ctx, "Baguette")
        self.assertEqual(
            baguette.per_day[self.day2],
            DayQuantities(order_qty=0, stock_qty=11, total=11),
        )
        self.assertEqual(ctx.day_totals[self.day2], TotalData(order=0, stock=11, total=11))

    def test_actieve_nulproducten_blijven_in_context(self) -> None:
        ctx = get_production_context(self.tenant, self.day1, self.day3)

        names = {
            product.product_name for category in ctx.categories for product in category.products
        }
        self.assertEqual(names, {"Baguette", "Croissant", "Desembrood"})
        for category in ctx.categories:
            for product in category.products:
                self.assertEqual(product.grand_total, TotalData())

    def test_gedeelde_scope_houdt_querybudget_op_vier(self) -> None:
        self._create_order(self.day1, [(self.desembrood, 2)])
        self._create_stock(self.croissant, self.day3, 5)

        with self.assertNumQueries(4):
            get_production_context(self.tenant, self.day1, self.day3)


class TestCategorySorting(ProductionContextTestCase):
    """Test category sorting by display_order and name."""

    def test_categories_sorted_by_display_order(self) -> None:
        """Categories are sorted by display_order, then name."""
        self._create_order(self.day1, [(self.desembrood, 5), (self.croissant, 3)])

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        # Brood (display_order=1) before Gebak (display_order=2)
        self.assertEqual(ctx.categories[0].name, "Brood")
        self.assertEqual(ctx.categories[1].name, "Gebak")

    def test_categories_with_same_display_order_sorted_by_name(self) -> None:
        """Categories with equal display_order are sorted alphabetically."""
        # Create a third category with same display_order as Brood
        cat_zoet = ProductCategory.objects.create(
            tenant=self.tenant, name="Zoet", slug="zoet", display_order=1
        )
        zoet_product = self._create_product("Appeltaart", "APT001", categories=[cat_zoet])

        self._create_order(self.day1, [(self.desembrood, 5), (zoet_product, 3)])

        ctx = get_production_context(self.tenant, self.day1, self.day1)

        # Both have display_order=1, so alphabetical: Brood < Zoet
        self.assertEqual(ctx.categories[0].name, "Brood")
        self.assertEqual(ctx.categories[1].name, "Zoet")


class TestWeightGrams(ProductionContextTestCase):
    """Test weight_grams is correctly passed through."""

    def _find_product(self, ctx: ProductionContext, product_name: str) -> ProductData:
        for cat in ctx.categories:
            for p in cat.products:
                if p.product_name == product_name:
                    return p
        self.fail(f"Product '{product_name}' not found in context")

    def test_weight_grams_present(self) -> None:
        """Product with weight_grams has it in ProductData."""
        ctx = get_production_context(self.tenant, self.day1, self.day1)

        desem = self._find_product(ctx, "Desembrood")
        self.assertEqual(desem.weight_grams, 800)

    def test_weight_grams_none(self) -> None:
        """Product without weight_grams has None in ProductData."""
        ctx = get_production_context(self.tenant, self.day1, self.day1)

        croissant = self._find_product(ctx, "Croissant")
        self.assertIsNone(croissant.weight_grams)
