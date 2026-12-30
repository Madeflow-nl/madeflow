"""Contextcontract voor gevraagd aantal, batchtotaal en portiegewicht."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_planning import BatchPlan
from production.services.batch_preparation import (
    ProductCalculationBundle,
    build_product_calculation_bundle,
)
from production.services.preparation import build_preparation_context
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.productgewicht import kies_hele_batches


class BatchPreparationContextTests(MadeFlowTestCase):
    day = date(2026, 9, 2)

    def _context(self, product: Product, quantity: int) -> ProductionContext:
        data = ProductData(
            product_id=product.id,
            product_name=product.name,
            has_recipe=True,
            weight_grams=product.weight_grams,
            per_day={self.day: DayQuantities(order_qty=quantity, total=quantity)},
            grand_total=TotalData(order=quantity, total=quantity),
        )
        return ProductionContext(
            days=[self.day],
            categories=[CategoryData("Koek", 0, [data], {self.day: TotalData()}, TotalData())],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )

    def _product(self, *, batch: bool, weight: int = 143) -> Product:
        final_weight = Decimal("142.86") if batch else Decimal("501")
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Boterkoek" if batch else "Gewoon brood",
            final_weight=final_weight,
            default_quantity=42,
            batch_invoer=batch,
            production_loss=0,
            bake_loss=0,
        )
        flour = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=flour,
            percentage=100,
            amount_grams=final_weight * 42,
            input_mode="gram",
            is_flour=True,
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name=recipe.name,
            sku=f"CTX-{recipe.name}",
            vat_category=self.vat_laag,
            recipe=recipe,
            weight_grams=weight,
            is_active=True,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def test_43_keeps_demand_and_separates_planned_total_from_portion(self) -> None:
        product = self._product(batch=True)
        production_ctx = self._context(product, 43)
        bundle = build_product_calculation_bundle(production_ctx, complete_batches=True)

        with self.assertNumQueries(0):
            context = build_preparation_context(
                production_ctx,
                self.day,
                self.day,
                self.tenant.name,
                calculation_bundle=bundle,
            )

        prepared = context.products[0]
        self.assertEqual(prepared.quantity, 43)
        self.assertEqual(prepared.portioneergewicht_g, 12000)
        self.assertEqual(prepared.portion_weight_g, 143)
        self.assertEqual(prepared.batch_count, 2)

    def test_non_batch_and_legacy_dict_keep_existing_values(self) -> None:
        product = self._product(batch=False, weight=501)
        production_ctx = self._context(product, 2)
        bundle = build_product_calculation_bundle(production_ctx)

        context = build_preparation_context(
            production_ctx,
            self.day,
            self.day,
            self.tenant.name,
            precomputed=bundle.results,
        )

        prepared = context.products[0]
        self.assertEqual(prepared.quantity, 2)
        self.assertEqual(prepared.portioneergewicht_g, 1002)
        self.assertEqual(prepared.portion_weight_g, 501)
        self.assertIsNone(prepared.batch_count)

    def test_non_positive_planned_quantity_fails_closed(self) -> None:
        product = self._product(batch=True)
        production_ctx = self._context(product, 43)
        valid = build_product_calculation_bundle(production_ctx, complete_batches=True)
        malformed = ProductCalculationBundle(
            results=valid.results,
            batch_plans={product.id: BatchPlan(batch_count=1, planned_quantity=0)},
        )

        with self.assertRaisesRegex(ValueError, "Gepland aantal"):
            build_preparation_context(
                production_ctx,
                self.day,
                self.day,
                self.tenant.name,
                calculation_bundle=malformed,
            )
