"""
Recipe allergen aggregation service.

Collects allergens from recipe ingredients with source traceability.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.constants import EU_ALLERGEN_LABELS

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.recipe_calc import NestedRecipeInfo


# parity met het andere pad bewaakt door recipes/tests/test_allergen_parity.py - wijzig je dit, draai die test
def aggregate_recipe_allergens(recipe: Recipe, lezer: Any = None) -> dict[str, Any]:
    """
    Collect all allergens from a recipe's ingredients with source traceability.

    Recursively includes allergens from child recipes (composed recipes).

    Args:
        recipe: Recipe model instance.
        lezer: optional reader with ``regels(recipe)`` and ``koppels(recipe)`` (pairs of
            koppel and child), for a version in memory (``versie_lezen``, R14e); default the tables.

    Returns:
        Dict with:
        - allergens: list of {code, label, sources} sorted by code
        - missing: list of ingredient names without allergen data
        - unconfirmed: list of {id, name, ontbreekt} for ingredients whose allergens nobody
          confirmed yet (``allergenen_onbevestigd``); ``ontbreekt`` names what still lacks
          (allergenen, voeding, prijs). Drives "N ingrediënten nog aanvullen" in the recipe.
    """
    allergen_map: dict[str, set[str]] = {}
    missing: list[str] = []
    unconfirmed: list[dict[str, Any]] = []

    # Own ingredients
    own_ingredients = (
        lezer.regels(recipe)
        if lezer is not None
        else recipe.recipe_ingredients.select_related("ingredient").order_by("display_order")
    )
    for ri in own_ingredients:
        if ri.ingredient.allergens:
            for code in ri.ingredient.allergens:
                allergen_map.setdefault(code, set()).add(ri.ingredient.name)
        elif not ri.ingredient.allergen_free:
            missing.append(ri.ingredient.name)
        if ri.ingredient.allergenen_onbevestigd:
            unconfirmed.append(_aanvullen_item(ri.ingredient))

    # Child recipes (recursive)
    kinderen = (
        [kind for _koppel, kind in lezer.koppels(recipe)]
        if lezer is not None
        else [comp.child_recipe for comp in recipe.components.select_related("child_recipe")]
    )
    for kind in kinderen:
        child_result = aggregate_recipe_allergens(kind, lezer)
        for allergen in child_result["allergens"]:
            for source in allergen["sources"]:
                allergen_map.setdefault(allergen["code"], set()).add(source)
        missing.extend(child_result["missing"])
        unconfirmed.extend(child_result["unconfirmed"])

    # Build sorted result
    allergens = []
    for code in sorted(allergen_map.keys()):
        allergens.append(
            {
                "code": code,
                "label": EU_ALLERGEN_LABELS.get(code, code),
                "sources": sorted(allergen_map[code]),
            }
        )

    # Deduplicate missing
    seen: set[str] = set()
    unique_missing: list[str] = []
    for name in missing:
        if name not in seen:
            seen.add(name)
            unique_missing.append(name)

    unique_unconfirmed = list({item["id"]: item for item in unconfirmed}.values())

    return {
        "allergens": allergens,
        "missing": unique_missing,
        "unconfirmed": unique_unconfirmed,
    }


def _aanvullen_item(ingredient: Any) -> dict[str, Any]:
    """Wat er van een onbevestigd ingrediënt nog openstaat, in vaste volgorde."""
    from recipes.nutrition_data import NUTRITION_FIELDS

    ontbreekt = ["allergenen"]
    if any(getattr(ingredient, f) is None for f in NUTRITION_FIELDS):
        ontbreekt.append("voeding")
    if ingredient.cost_per_kg is None:
        ontbreekt.append("prijs")
    return {"id": ingredient.id, "name": ingredient.name, "ontbreekt": ontbreekt}


def unconfirmed_allergen_ingredients(recipe: Recipe) -> list[dict[str, Any]]:
    """Ingredienten (recept + subrecepten, recursief) die nog GEEN allergeen-controle hebben:
    geen allergenen ingevuld EN niet als 'gecontroleerd allergeen-vrij' gemarkeerd.

    Gededupt op ingredient-id; volgt dezelfde component-traversal als
    `aggregate_recipe_allergens` (dus consistent met het etiket-pad), met een visited-guard
    tegen cyclische data. Voedt het in-context oplos-paneel: per regel `id` + `name`."""
    result: dict[int, dict[str, Any]] = {}
    visited: set[int] = set()

    def _walk(r: Recipe) -> None:
        if r.id in visited:
            return
        visited.add(r.id)
        for ri in r.recipe_ingredients.select_related("ingredient").order_by("display_order"):
            ing = ri.ingredient
            if not ing.allergens and not ing.allergen_free:
                result.setdefault(ing.id, {"id": ing.id, "name": ing.name})
        for comp in r.components.select_related("child_recipe"):
            _walk(comp.child_recipe)

    _walk(recipe)
    return list(result.values())


def genest_regel(ri: Any) -> dict[str, Any]:
    """Eén regel van een genest subrecept zoals het detail hem toont (ook voor een regel in het
    geheugen, ``versie_lezen``)."""
    return {
        "regel_id": ri.id,
        "name": ri.ingredient.name,
        "ingredient_id": ri.ingredient.id,
        "amount_grams": float(ri.amount_grams or Decimal("0")),
        "percentage": float(ri.percentage) if ri.percentage else None,
        "is_flour": ri.is_flour,
        "category": ri.ingredient.category,
        "allergens": ri.ingredient.allergens,
        "allergen_free": ri.ingredient.allergen_free,
    }


def get_all_nested_compositions(
    recipe_id: int,
    depth: int = 0,
    max_depth: int = 5,
    via: str | None = None,
) -> list[NestedRecipeInfo]:
    """
    Recursively get all nested sub-recipes as flat list.

    For example: Roggebrood → Roggevoordeeg → Desemstarter
    Returns both Roggevoordeeg and Desemstarter as separate entries,
    with Desemstarter having via="Roggevoordeeg".

    Args:
        recipe_id: ID of the recipe to get nested compositions for
        depth: Current recursion depth (0 = direct children)
        max_depth: Maximum recursion depth to prevent infinite loops
        via: Name of the intermediate recipe (for nested recipes)

    De grammen per regel zijn de opgeslagen getallen; wie geschaalde grammen toont, vraagt ze aan
    ``bereken`` (``nested_compositions_for_display``, ADR-0028). Geen eigen schaalfactor meer.

    Returns:
        List of NestedRecipeInfo for all nested sub-recipes
    """
    from recipes.models import RecipeComposition
    from recipes.services.recipe_calc import NestedRecipeInfo

    if depth >= max_depth:
        return []

    compositions = (
        RecipeComposition.objects.filter(parent_recipe_id=recipe_id)
        .select_related("child_recipe")
        .prefetch_related("child_recipe__recipe_ingredients__ingredient")
        .order_by("display_order")
    )

    result: list[NestedRecipeInfo] = []

    for comp in compositions:
        child = comp.child_recipe

        # Build ingredients list
        ingredients = [
            genest_regel(ri) for ri in child.recipe_ingredients.order_by("display_order")
        ]

        result.append(
            NestedRecipeInfo(
                recipe_id=child.id,
                recipe_name=child.name,
                depth=depth,
                via=via,
                parent_recipe_id=recipe_id,
                prep_time_hours=child.prep_time_hours,
                ingredients=ingredients,
                scale_factor=Decimal("1"),
                composition_percentage=float(comp.percentage) if comp.percentage else None,
            )
        )

        # Recursively get sub-sub-recipes
        nested = get_all_nested_compositions(
            recipe_id=child.id,
            depth=depth + 1,
            max_depth=max_depth,
            via=child.name,  # directe ouder op elke diepte (niet de eerste blijven herhalen)
        )
        result.extend(nested)

    return result
