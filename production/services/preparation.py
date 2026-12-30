"""
Preparation context builder for bereidingsoverzicht PDF.

Combines production quantities with recipe calculations, grouping
components into voorbereiding (page 1) and productie (page 2).
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from production.dataclasses import (
    PreparationContext,
    PreparationProduct,
    ProductData,
    ProductionContext,
)
from production.services.batch_planning import BatchPlan
from production.services.batch_preparation import (
    ProductCalculationBundle,
    build_product_calculation_bundle,
)
from production.services.preparation_index import build_preparation_index
from production.services.preparation_sections import (
    _should_show_in_preparation as _should_show_in_preparation,
)
from production.services.preparation_sections import (
    _sort_preparation_sections as _sort_preparation_sections,
)
from production.services.preparation_sections import (
    build_preparation_sections,
)
from recipes.services.recipe_calc import CalculationResult, calculate


def compute_product_calc_results(
    production_ctx: ProductionContext,
) -> dict[int, CalculationResult]:
    """Roep `calculate()` eenmalig aan voor elk product met recept en qty > 0, in hele batches
    zoals het werkvel (``compute_product_calculation_bundle``).

    Retourneert `{product_id: CalculationResult}`. Wordt gedeeld door
    `build_preparation_context` en `enrich_context_with_recipes` zodat de
    calc-engine maar één keer per product runt (was voorheen 2×).

    Producten zonder weight_grams of met mislukte calc worden overgeslagen
    (warning op ctx.warnings); caller hoeft zelf niet opnieuw te filteren.
    """
    return compute_product_calculation_bundle(production_ctx).results


def compute_product_calculation_bundle(
    production_ctx: ProductionContext,
) -> ProductCalculationBundle:
    """De bundel van planning (matrix, bereidingscontext) en werkvel: één functie, zodat ze niet
    uiteen kunnen lopen (R8b1). Hele batches waar het product dat vastgelegd heeft
    (``Product.hele_batches``); verder per stuk op het productgewicht."""
    return build_product_calculation_bundle(
        production_ctx,
        complete_batches=True,
        _calculator=calculate,
    )


def _resolve_precomputed(
    production_ctx: ProductionContext,
    precomputed: dict[int, CalculationResult] | None,
    calculation_bundle: ProductCalculationBundle | None,
) -> tuple[dict[int, CalculationResult], dict[int, BatchPlan], dict[int, int]]:
    if precomputed is not None and calculation_bundle is not None:
        raise ValueError("Geef precomputed of calculation_bundle, niet allebei")
    if calculation_bundle is not None:
        return (
            calculation_bundle.results,
            calculation_bundle.batch_plans,
            calculation_bundle.gewichten,
        )
    if precomputed is not None:
        return precomputed, {}, {}
    bundel = compute_product_calculation_bundle(production_ctx)
    return bundel.results, bundel.batch_plans, bundel.gewichten


def _build_preparation_product(
    product: ProductData,
    result: CalculationResult,
    batch_plan: BatchPlan | None,
    versie: int | None = None,
    gewicht: int | None = None,
) -> PreparationProduct:
    planned_quantity = batch_plan.planned_quantity if batch_plan is not None else result.quantity
    if planned_quantity < 1:
        raise ValueError("Gepland aantal moet minimaal 1 zijn")
    planned_dough_weight_g = int(
        result.total_dough_weight.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    portion_weight_g = int(
        (result.total_dough_weight / planned_quantity).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    return PreparationProduct(
        product_id=product.product_id,
        product_name=product.product_name,
        quantity=product.grand_total.total,
        # ``gewicht``: uit de geplande receptversie waarmee gerekend is, als dat afwijkt van live.
        weight_g=(gewicht if gewicht is not None else product.weight_grams) or 0,
        portioneergewicht_g=planned_dough_weight_g,
        portion_weight_g=portion_weight_g,
        batch_count=batch_plan.batch_count if batch_plan is not None else None,
        versie=versie,
    )


def build_preparation_context(
    production_ctx: ProductionContext,
    date_from: date,
    date_to: date,
    bakery_name: str,
    *,
    precomputed: dict[int, CalculationResult] | None = None,
    calculation_bundle: ProductCalculationBundle | None = None,
) -> PreparationContext:
    """Bouw PreparationContext uit ProductionContext + receptberekeningen.

    Als `precomputed` is gegeven (via `compute_product_calc_results`) worden
    die hergebruikt; anders berekent deze functie zelf (backward compatible).
    Caller die ook `enrich_context_with_recipes` draait moet de dict delen
    om dubbele calc-calls te voorkomen.
    """
    calc_map, batch_plans, gewichten = _resolve_precomputed(
        production_ctx, precomputed, calculation_bundle
    )

    products: list[PreparationProduct] = []
    calc_results: list[CalculationResult] = []

    for cat in production_ctx.categories:
        for product in cat.products:
            result = calc_map.get(product.product_id)
            if result is None:
                continue
            batch_plan = batch_plans.get(product.product_id)
            products.append(
                _build_preparation_product(
                    product,
                    result,
                    batch_plan,
                    production_ctx.receptversies.get(product.product_id),
                    gewichten.get(product.product_id),
                )
            )
            calc_results.append(result)

    index = build_preparation_index(calc_results)
    preparation_sections, production_sections = build_preparation_sections(index, len(products))

    return PreparationContext(
        products=products,
        preparation_sections=preparation_sections,
        production_sections=production_sections,
        date_from=date_from,
        date_to=date_to,
        bakery_name=bakery_name,
    )
