"""Batchmetadata van orchestrator tot aan het werkvelfamilieproduct."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    FamilyProduct,
    ProductData,
    ProductFamily,
    ProductionContext,
    TotalData,
)
from production.pdfs.bereiding_v2 import generate_bereidingsoverzicht_pdf
from production.pdfs.bereiding_v2_werkvel import product_caption
from production.services.preparation import compute_product_calc_results
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.productgewicht import kies_hele_batches


class BatchFamilyPropagationTests(MadeFlowTestCase):
    day = date(2026, 9, 2)

    def _product(self, *, batch: bool = True, weight: int = 143) -> Product:
        final_weight = Decimal("142.86") if batch else Decimal(str(weight))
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
            sku=f"FAM-{recipe.name}",
            vat_category=self.vat_laag,
            recipe=recipe,
            weight_grams=weight,
            is_active=True,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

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

    def _rendered_family_product(self, product: Product, quantity: int) -> FamilyProduct:
        production_ctx = self._context(product, quantity)
        with patch("production.pdfs.bereiding_v2.generate_werkvel_pdf") as render:
            render.return_value = SimpleNamespace(pdf=b"pdf")
            pdf = generate_bereidingsoverzicht_pdf(
                production_ctx,
                self.tenant,
                date_from=self.day,
                date_to=self.day,
            )
        self.assertEqual(pdf, b"pdf")
        families = cast(list[ProductFamily], render.call_args.args[1])
        return families[0].products[0]

    def test_43_reaches_family_as_demand_total_portion_and_two_batches(self) -> None:
        family_product = self._rendered_family_product(self._product(), 43)

        self.assertEqual(family_product.quantity, 43)
        self.assertEqual(family_product.dough_weight_g, 12000)
        self.assertEqual(family_product.portion_weight_g, 143)
        self.assertEqual(family_product.batch_count, 2)
        self.assertEqual(
            product_caption(family_product),
            "43 × 143g gebakken · afwegen 143g · 2 batches",
        )

    def test_42_is_one_batch_and_non_batch_has_no_metadata(self) -> None:
        batch_product = self._rendered_family_product(self._product(), 42)
        normal_product = self._rendered_family_product(self._product(batch=False, weight=501), 2)

        self.assertEqual(batch_product.batch_count, 1)
        self.assertEqual(batch_product.dough_weight_g, 6000)
        self.assertIsNone(normal_product.batch_count)
        self.assertEqual(normal_product.portion_weight_g, 501)

    def test_planning_rekent_in_hele_batches_zoals_het_werkvel(self) -> None:
        # R8b1: de planning (matrix, bereidingscontext) en het werkvel delen één bundel; tot R8b1
        # rekende de planning 43 x 143 g per stuk.
        product = self._product()

        results = compute_product_calc_results(self._context(product, 43))

        self.assertEqual(results[product.id].quantity, 84)
