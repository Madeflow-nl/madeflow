"""Tests proving production recipe integration Ingredient queries are tenant-isolated."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.recipe_integration import enrich_context_with_recipes
from products.models import Product, VatCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient


class ProductionIngredientTenantIsolationTest(TestCase):
    """Query 5: enrich_context_with_recipes ingredient category lookup is tenant-scoped."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.load()
        self.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant_a,
            slug="laag",
            defaults={"name": "BTW laag", "rate": Decimal("9")},
        )[0]

        # Tenant A ingredient
        self.flour_a = Ingredient.objects.create(
            tenant=self.tenant_a,
            name="IsoFlour",
            category="bloem",
        )
        self.water_a = Ingredient.objects.create(
            tenant=self.tenant_a,
            name="IsoWater",
            category="vloeistof",
        )

        # Tenant B ingredient with SAME IDs range but different category
        self.flour_b = Ingredient.objects.create(
            tenant=self.tenant_b,
            name="IsoFlour",
            category="bloem",
        )

        # Recipe for tenant A
        self.recipe_a = Recipe.objects.create(
            tenant=self.tenant_a,
            name="IsoTestbrood",
            final_weight=Decimal("500"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe_a,
            ingredient=self.flour_a,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe_a,
            ingredient=self.water_a,
            percentage=Decimal("65"),
            is_flour=False,
            display_order=1,
        )

        # Product for tenant A
        self.product_a = Product.objects.create(
            tenant=self.tenant_a,
            name="Iso Brood",
            recipe=self.recipe_a,
            weight_grams=500,
            vat_category=self.vat,
        )

    def _make_ctx(self, product: Product, quantity: int) -> ProductionContext:
        """Build a minimal ProductionContext for one product."""
        day = date(2026, 3, 16)
        product_data = ProductData(
            product_id=product.id,
            product_name=product.name,
            has_recipe=product.recipe is not None,
            weight_grams=product.weight_grams,
            per_day={day: DayQuantities(order_qty=quantity, stock_qty=0, total=quantity)},
            grand_total=TotalData(order=quantity, stock=0, total=quantity),
        )
        return ProductionContext(
            days=[day],
            categories=[
                CategoryData(
                    name="Test",
                    display_order=0,
                    products=[product_data],
                    day_totals={day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={day: TotalData()},
            grand_total=TotalData(),
        )

    def test_ingredient_categories_scoped_to_tenant(self) -> None:
        """enrich_context_with_recipes must only look up categories from the given tenant."""
        ctx = self._make_ctx(self.product_a, quantity=10)
        enrich_context_with_recipes(ctx, self.tenant_a)

        pd = ctx.categories[0].products[0]
        assert pd.recipe_data is not None

        # Categories should be resolved from tenant A's ingredients
        ing_map = {i.name: i for i in pd.recipe_data.ingredients}
        self.assertEqual(ing_map["IsoFlour"].category, "bloem")
        self.assertEqual(ing_map["IsoWater"].category, "vloeistof")

    def test_wrong_tenant_gives_empty_categories(self) -> None:
        """Using tenant B for tenant A's product should not resolve ingredient categories."""
        ctx = self._make_ctx(self.product_a, quantity=10)
        enrich_context_with_recipes(ctx, self.tenant_b)

        pd = ctx.categories[0].products[0]
        assert pd.recipe_data is not None

        # Tenant B should not resolve tenant A's ingredient IDs -> fallback "overig"
        for ing in pd.recipe_data.ingredients:
            self.assertEqual(ing.category, "overig")
