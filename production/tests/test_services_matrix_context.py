"""Presentatiehelpers lezen dezelfde geladen matrix zonder databasewerk."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    ProductionRecipeData,
    ProductionWarning,
    TotalData,
)
from production.services.matrix_context import (
    build_matrix_day_columns,
    build_matrix_ingredient_totals,
    build_matrix_json_data,
    load_extra_matrix_products,
    load_matrix_context,
    load_matrix_custom_texts,
    load_matrix_recipe_links,
    prepare_matrix_display,
)
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient


class MatrixPresentationTests(MadeFlowTestCase):
    def test_builders_keep_day_order_shared_quantities_and_decimal_source(self) -> None:
        days = [date(2026, 5, 7), date(2026, 5, 6)]
        quantities = {days[0]: DayQuantities(2, 3, 5), days[1]: DayQuantities(7, 11, 18)}
        totals = {days[0]: TotalData(2, 3, 5), days[1]: TotalData(7, 11, 18)}
        product = ProductData(10, "Brood", False, None, quantities, TotalData(9, 14, 23))
        category = CategoryData("Brood", 1, [product], totals, product.grand_total)
        source = Decimal("12.345")
        ctx = ProductionContext(
            days,
            [category],
            totals,
            product.grand_total,
            warnings=[ProductionWarning("Brood", "Eerste"), ProductionWarning("Brood", "Laatste")],
            recipe_data=ProductionRecipeData(
                {"Meel": source}, {"speciaal_spul": [("Meel", source)]}
            ),
        )
        stock = {10: 4}
        with self.assertNumQueries(0):
            prepare_matrix_display(ctx)
            columns = build_matrix_day_columns(ctx)
            ingredients = build_matrix_ingredient_totals(ctx)
            data = build_matrix_json_data(
                ctx,
                period="custom",
                date_from=days[1],
                date_to=days[0],
                selected_day=days[1].isoformat(),
                stock_levels=stock,
            )
        self.assertEqual([col["date"] for col in columns], days)
        self.assertIs(vars(product)["per_day_list"][0], quantities[days[0]])
        self.assertIs(vars(category)["day_totals_list"][1], totals[days[1]])
        self.assertIs(vars(ctx)["day_totals_list"][0], totals[days[0]])
        self.assertEqual(vars(product)["warning_message"], "Laatste")
        self.assertEqual(ingredients, [("Speciaal Spul", [("Meel", 12.345)])])
        assert ctx.recipe_data is not None
        self.assertIs(ctx.recipe_data.ingredient_totals["Meel"], source)
        self.assertEqual(data["stockData"], {10: [3, 11]})
        self.assertEqual(data["orderData"], {10: [2, 7]})
        self.assertIs(data["voorraadStanden"], stock)

    def test_empty_context_keeps_empty_shapes_without_queries(self) -> None:
        day = date(2026, 5, 6)
        ctx = ProductionContext([], [], {}, TotalData())
        with self.assertNumQueries(0):
            prepare_matrix_display(ctx)
            self.assertEqual(build_matrix_day_columns(ctx), [])
            self.assertEqual(build_matrix_ingredient_totals(ctx), [])
            data = build_matrix_json_data(
                ctx, period="today", date_from=day, date_to=day, selected_day=None, stock_levels={}
            )
        self.assertEqual(data["days"], [])
        self.assertEqual(data["stockData"], {})
        self.assertEqual(data["catProducts"], {})
        self.assertIsNone(data["selectedDay"])


class MatrixQueryTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.day = timezone.localdate()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Recept", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem"),
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zeta",
            sku="ZETA",
            vat_category=self.vat_laag,
            recipe=self.recipe,
            weight_grams=500,
        )
        foreign_recipe = Recipe.objects.create(tenant=self.other_tenant, name="Geheim recept")
        self.foreign = Product.objects.create(
            tenant=self.other_tenant,
            name="Geheim",
            sku="GEHEIM",
            vat_category=self.other_vat_laag,
            recipe=foreign_recipe,
        )
        for product, tenant, customer, text in (
            (self.product, self.tenant, self.customer, "Eigen tekst"),
            (self.foreign, self.other_tenant, self.other_customer, "Geheim"),
        ):
            order = Order.objects.create(
                tenant=tenant,
                customer=customer,
                order_date=timezone.now(),
                production_date=self.day,
                status="processing",
                total=Decimal("2"),
            )
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=2,
                unit_price=Decimal("1"),
                total_price=Decimal("2"),
                custom_text=text,
            )

    def test_loaded_context_has_own_quantities_and_recipe_links_are_tenant_scoped(self) -> None:
        ctx = load_matrix_context(tenant=self.tenant, date_from=self.day, date_to=self.day)
        product = ctx.categories[0].products[0]
        self.assertEqual(product.product_id, self.product.pk)
        self.assertEqual(product.grand_total.total, 2)
        assert product.recipe_data is not None
        self.assertEqual(product.recipe_data.recipe_name, "Recept")
        ctx.categories[0].products.append(
            ProductData(self.foreign.pk, "Geheim", True, None, {}, TotalData())
        )
        with self.assertNumQueries(1):
            urls, names = load_matrix_recipe_links(ctx, tenant=self.tenant)
        self.assertEqual(
            urls, {self.product.pk: reverse("recipes:recipe_detail", args=[self.recipe.pk])}
        )
        self.assertEqual(names, {self.product.pk: "Recept"})

    def test_extra_products_are_sorted_and_exclude_foreign_shipping_and_hidden(self) -> None:
        alpha = Product.objects.create(
            tenant=self.tenant, name="Alpha", sku="ALPHA", vat_category=self.vat_laag
        )
        for flag in ("is_shipping_fee", "exclude_from_production"):
            Product.objects.create(
                tenant=self.tenant, name=flag, sku=flag, vat_category=self.vat_laag, **{flag: True}
            )
        empty = ProductionContext([], [], {}, TotalData())
        with self.assertNumQueries(1):
            extra = load_extra_matrix_products(empty, tenant=self.tenant)
        self.assertEqual(extra, [(alpha.pk, "Alpha"), (self.product.pk, "Zeta")])
        loaded = load_matrix_context(tenant=self.tenant, date_from=self.day, date_to=self.day)
        self.assertEqual(load_extra_matrix_products(loaded, tenant=self.tenant), [])

    def test_custom_text_loader_is_tenant_scoped_and_empty_outside_the_range(self) -> None:
        with self.assertNumQueries(1):
            result = load_matrix_custom_texts(
                tenant=self.tenant, date_from=self.day, date_to=self.day
            )
        self.assertEqual([group["date"] for group in result], [self.day])
        self.assertEqual([line["custom_text"] for line in result[0]["lines"]], ["Eigen tekst"])
        self.assertEqual(
            load_matrix_custom_texts(
                tenant=self.tenant,
                date_from=self.day + timedelta(days=1),
                date_to=self.day + timedelta(days=1),
            ),
            [],
        )
