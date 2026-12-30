"""
Recipe ingredient declaration service.

Generates EU 1169/2011-compliant ingredient declarations.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.recipe_calc import CalculationResult


# parity met het andere pad bewaakt door recipes/tests/test_declaration_parity.py - wijzig je dit, draai die test
def generate_ingredient_declaration(
    recipe: Recipe,
    calculation_result: CalculationResult,
) -> str:
    """
    Generate EU 1169/2011-compliant ingredient declaration.

    Ingredients are sorted by weight (heaviest first, legally required).
    Allergen-containing ingredients are in UPPERCASE wrapped in <strong>.

    Args:
        recipe: Recipe model instance.
        calculation_result: Result from ``bereken`` (of de facade ``calculate()``).

    Returns:
        HTML string, e.g. '<strong>TARWEBLOEM</strong>, water, <strong>BOTER</strong>, zout'
    """
    from recipes.models import Ingredient

    # Collect all ingredient IDs from calculation result
    ingredient_ids: set[int] = set()
    for comp in calculation_result.components:
        for ir in comp.ingredients:
            ingredient_ids.add(ir.ingredient_id)

    # Bulk fetch ingredient objects for allergen lookup
    ingredients_by_id = {
        obj.id: obj
        for obj in Ingredient.objects.filter(id__in=ingredient_ids, tenant=recipe.tenant)
    }
    # Also build name→object map for declaration lookup
    ingredients_by_name = {obj.name: obj for obj in ingredients_by_id.values()}

    # Sort ingredients by total weight (heaviest first), alphabetical tiebreaker
    sorted_ingredients = sorted(
        calculation_result.totals_per_ingredient.items(),
        key=lambda item: (-item[1], item[0]),
    )

    # Build declaration parts
    parts: list[str] = []
    for name, _weight in sorted_ingredients:
        ing_obj = ingredients_by_name.get(name)
        if ing_obj and ing_obj.allergens:
            parts.append(f"<strong>{name.upper()}</strong>")
        else:
            parts.append(name.lower())

    return ", ".join(parts)


def _collect_ingredients_by_percentage(
    recipe: Recipe,
    totals: dict[str, Decimal],
    seen_ids: set[int],
) -> None:
    """Recursively collect ingredient percentages, deduplicating by name."""
    from recipes.models import RecipeIngredient

    for ri in RecipeIngredient.objects.filter(recipe=recipe).select_related("ingredient"):
        name = ri.ingredient.name
        pct = ri.percentage or Decimal("0")
        totals[name] = totals.get(name, Decimal("0")) + pct
        seen_ids.add(ri.ingredient_id)

    for comp in recipe.components.select_related("child_recipe"):
        _collect_ingredients_by_percentage(comp.child_recipe, totals, seen_ids)


def generate_ingredient_declaration_from_percentages(recipe: Recipe) -> str:
    """
    Generate ingredient declaration sorted by baker's percentage (fallback zonder doorrekening).

    Recursively collects ingredients from the recipe and its child recipes.
    Duplicate ingredients (same name in parent + child) are merged by summing percentages.
    Allergen-containing ingredients are in UPPERCASE wrapped in <strong>.

    Args:
        recipe: Recipe model instance.

    Returns:
        HTML string, e.g. '<strong>TARWEBLOEM</strong>, water, zout'
    """
    from recipes.models import Ingredient

    totals: dict[str, Decimal] = {}
    seen_ids: set[int] = set()
    _collect_ingredients_by_percentage(recipe, totals, seen_ids)

    if not totals:
        return ""

    ingredients_by_id = {
        obj.id: obj for obj in Ingredient.objects.filter(id__in=seen_ids, tenant=recipe.tenant)
    }
    ingredients_by_name = {obj.name: obj for obj in ingredients_by_id.values()}

    sorted_ingredients = sorted(totals.items(), key=lambda item: item[1], reverse=True)

    parts: list[str] = []
    for name, _pct in sorted_ingredients:
        ing_obj = ingredients_by_name.get(name)
        if ing_obj and ing_obj.allergens:
            parts.append(f"<strong>{name.upper()}</strong>")
        else:
            parts.append(name.lower())

    return ", ".join(parts)
