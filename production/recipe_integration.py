"""
Recipe integration for the production context.

Enriches ProductionContext with recipe calculation data:
- Per product: ingredient list with calculated weights
- Aggregated: ingredient totals and totals grouped by category
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from core.logging import get_logger
from core.models import Tenant
from production.dataclasses import (
    IngredientData,
    ProductionContext,
    ProductionRecipeData,
    RecipeProductData,
)
from recipes.services.recipe_calc import CalculationResult

logger = get_logger(__name__)


@dataclass
class _RawCalcResult:
    """Intermediate result before category lookup."""

    recipe_name: str
    quantity: int
    ingredients: list[tuple[str, Decimal, int]]  # (name, grams, ingredient_id)


def enrich_context_with_recipes(
    ctx: ProductionContext,
    tenant: Tenant,
    *,
    precomputed: dict[int, CalculationResult] | None = None,
) -> ProductionContext:
    """
    Enrich a ProductionContext with recipe calculation data.

    For each product that has a recipe, calculates ingredient weights based on
    the product's grand total quantity. Products without recipes or without
    weight_grams are skipped with warnings. Exceptions from the recipe
    calculation service are caught and logged as warnings.

    Mutates and returns the same ctx object.

    Args:
        ctx: ProductionContext to enrich.
        tenant: Tenant instance for scoping ingredient queries.

    Returns:
        The same ProductionContext with recipe_data fields populated.
    """
    # Calc-results ophalen: precomputed (gedeeld met build_preparation_context)
    # of zelf berekenen via de centrale helper.
    if precomputed is None:
        from production.services.preparation import compute_product_calc_results

        precomputed = compute_product_calc_results(ctx)

    # Converteer CalculationResult → _RawCalcResult (ingredient-lijst met IDs).
    ingredient_ids: set[int] = set()
    calc_results: dict[int, _RawCalcResult] = {}
    for product_id, result in precomputed.items():
        ingredients: list[tuple[str, Decimal, int]] = []
        for comp in result.components:
            for ing in comp.ingredients:
                ingredient_ids.add(ing.ingredient_id)
                ingredients.append((ing.ingredient_name, ing.grams, ing.ingredient_id))
        calc_results[product_id] = _RawCalcResult(
            recipe_name=result.recipe_name,
            quantity=result.quantity,
            ingredients=ingredients,
        )

    # Bulk-fetch ingredient categories
    from recipes.models import Ingredient

    ingredient_category_map: dict[int, str] = {}
    if ingredient_ids:
        ingredient_category_map = dict(
            Ingredient.objects.filter(id__in=ingredient_ids, tenant=tenant).values_list(
                "id", "category"
            )
        )

    # Now build final IngredientData with categories and assign to products
    ingredient_totals: dict[str, Decimal] = defaultdict(Decimal)
    category_totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))

    for cat in ctx.categories:
        for product in cat.products:
            raw = calc_results.get(product.product_id)
            if raw is None:
                continue

            final_ingredients: list[IngredientData] = []
            for ing_name, ing_grams, ing_id in raw.ingredients:
                ing_category = ingredient_category_map.get(ing_id, "overig")
                final_ingredients.append(
                    IngredientData(name=ing_name, amount_grams=ing_grams, category=ing_category)
                )
                ingredient_totals[ing_name] += ing_grams
                category_totals[ing_category][ing_name] += ing_grams

            product.recipe_data = RecipeProductData(
                recipe_name=raw.recipe_name,
                quantity=raw.quantity,
                ingredients=final_ingredients,
            )

    # Build category-grouped totals as sorted list of tuples
    totals_by_category: dict[str, list[tuple[str, Decimal]]] = {}
    for cat_name, cat_ingredients in sorted(category_totals.items()):
        totals_by_category[cat_name] = sorted(cat_ingredients.items())

    ctx.recipe_data = ProductionRecipeData(
        ingredient_totals=dict(ingredient_totals),
        ingredient_totals_by_category=totals_by_category,
    )

    return ctx
