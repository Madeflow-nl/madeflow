"""Shared test base voor production-tests.

Bevat ``PreparationTestBase`` met seeded fixtures en helpers
(``_make_product``, ``_make_ctx``, ``_make_simple_recipe``,
``_make_composed_recipe``).

Patroon volgt ``api/tests/_base.py``: testklasses uit verschillende
test_*.py files erven hieruit, geen duplicatie van fixtures.
"""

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
from products.models import Product, VatCategory
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


class PreparationTestBase(TestCase):
    """Shared setup for preparation context tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]

        # Seeded ingredients
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        self.date_from = date(2026, 3, 18)
        self.date_to = date(2026, 3, 18)

    def _make_product(
        self,
        name: str = "Brood",
        recipe: Recipe | None = None,
        weight_grams: int | None = 500,
    ) -> Product:
        """Create a product optionally linked to a recipe."""
        return Product.objects.create(
            name=name,
            sku=f"TEST-{name}",
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=weight_grams,
            tenant=self.tenant,
        )

    def _make_ctx(self, products: list[tuple[Product, int]]) -> ProductionContext:
        """Build a minimal ProductionContext with given products and quantities."""
        day = self.date_from
        product_datas: list[ProductData] = []
        for product, qty in products:
            product_datas.append(
                ProductData(
                    product_id=product.id,
                    product_name=product.name,
                    has_recipe=product.recipe_id is not None,
                    weight_grams=product.weight_grams,
                    per_day={day: DayQuantities(order_qty=qty, stock_qty=0, total=qty)},
                    grand_total=TotalData(order=qty, stock=0, total=qty),
                )
            )
        return ProductionContext(
            days=[day],
            categories=[
                CategoryData(
                    name="Test",
                    display_order=0,
                    products=product_datas,
                    day_totals={day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={day: TotalData()},
            grand_total=TotalData(),
        )

    def _make_simple_recipe(self, name: str = "Testbrood") -> Recipe:
        """Create a simple recipe with 3 ingredients."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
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
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        return recipe

    def _make_composed_recipe(
        self,
        name: str,
        child_recipe: Recipe,
        child_role: str,
        child_percentage: Decimal = Decimal("40"),
    ) -> Recipe:
        """Create a composed recipe with own ingredients + a child component."""
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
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
            percentage=Decimal("60"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe,
            child_recipe=child_recipe,
            role=child_role,
            percentage=child_percentage,
            display_order=0,
        )
        return recipe
