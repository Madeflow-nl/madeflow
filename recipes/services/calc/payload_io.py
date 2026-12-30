"""Payload I/O — convert between Django models and calc engine types.

The screen no longer sends its own payload (COMMIT_15, ADR-0027): every payload is built here
from the database.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import Koppel, Regel, bepaal
from recipes.services.calc.types import (
    CalculationResult,
    ComponentPayload,
    ComponentResult,
    IngredientPayload,
    NutritionValues,
    RecipePayload,
)

if TYPE_CHECKING:
    from recipes.services.calc.stand import Bron

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DB → Payload
# ---------------------------------------------------------------------------


def build_payload_from_recipe(
    recipe: Recipe,
    quantity: int,
    piece_weight: Decimal,
    production_loss: Decimal = Decimal("0"),
    bake_loss: Decimal = Decimal("0"),
    doel_deeg: Decimal | None = None,
    standen: Bron | None = None,
) -> RecipePayload:
    """Build a RecipePayload tree from a Django Recipe instance.

    ``doel_deeg``: uitdrukkelijk doelgewicht deeg (zie ``engine.doelgewicht``). Productie,
    bereiding en massabalans geven het niet mee.

    ``standen`` (R14b, ``calc/stand.py``): per recept eerst de stand in het geheugen, anders de
    tabellen. *recipe* is dan al het recept met de velden van zijn stand (``Bron.recept``).

    *piece_weight* komt altijd van de aanroeper (``bereken``: het productgewicht, of de batch
    gedeeld door het aantal); het stuksgewicht van het recept leest deze bouwer niet (R16f).
    """
    ingredients = _build_ingredients(recipe) if standen is None else standen.regels(recipe, None)
    components = _build_components(recipe, visited=frozenset({recipe.pk}), bron=standen)
    rekenwijze, components = rekenwijze_tot_omzetting(
        recipe.pk, recipe.rekenwijze, ingredients, components
    )
    return RecipePayload(
        recipe_id=recipe.pk,
        recipe_name=recipe.name,
        tenant_slug=recipe.tenant.slug,
        quantity=quantity,
        piece_weight=piece_weight,
        production_loss=production_loss,
        bake_loss=bake_loss,
        ingredients=ingredients,
        components=components,
        doel_deeg=doel_deeg,
        rekenwijze=rekenwijze,
    )


_Q01 = Decimal("0.01")


def _build_ingredients(recipe: Recipe) -> tuple[IngredientPayload, ...]:
    """Convert recipe's RecipeIngredients to IngredientPayload tuple."""
    return tuple(
        ingredient_payload(ri, ri.ingredient, ri.pk)
        for ri in recipe.recipe_ingredients.select_related("ingredient").order_by("display_order")
    )


def ingredient_payload(ri: Any, ing: Ingredient, regel_id: int | None) -> IngredientPayload:
    """Eén regel voor de motor: de getallen van de rij *ri* (uit de tabel of een stand, R14b) en
    de gegevens van het ingrediënt."""
    return IngredientPayload(
        ingredient_id=ing.pk,
        name=ing.name,
        percentage=ri.percentage,
        amount_grams=ri.amount_grams,
        is_flour=ri.is_flour,
        category=ing.category,
        allergens=tuple(ing.allergens) if ing.allergens else (),
        allergen_free=ing.allergen_free,
        cost_per_kg=ing.cost_per_kg,
        energy_kj=ing.energy_kj,
        fat=ing.fat,
        saturated_fat=ing.saturated_fat,
        carbohydrates=ing.carbohydrates,
        sugars=ing.sugars,
        protein=ing.protein,
        salt=ing.salt,
        regel_id=regel_id,
        is_weekwater=ri.is_weekwater,
    )


def koppelingen_van(recipe: Recipe) -> list[tuple[RecipeComposition, Recipe]]:
    """De koppelingen van *recipe* uit de tabellen, met het subrecept."""
    return [
        (comp, comp.child_recipe)
        for comp in RecipeComposition.objects.filter(parent_recipe=recipe)
        .select_related("child_recipe")
        .order_by("display_order")
    ]


def _build_components(
    recipe: Recipe,
    visited: frozenset[int],
    bron: Bron | None = None,
    ouder: int | None = None,
) -> tuple[ComponentPayload, ...]:
    results: list[ComponentPayload] = []
    koppelingen = koppelingen_van(recipe) if bron is None else bron.koppels(recipe, ouder)
    for comp, child in koppelingen:
        if child.pk in visited:
            from recipes.services.calc.errors import CalculationError

            raise CalculationError(
                f"Circular reference detected: recipe '{child.name}' "
                f"(id={child.pk}) references itself"
            )
        child_visited = visited | {child.pk}
        if bron is not None:
            child = bron.recept(child, recipe.pk)
        kind_regels = _build_ingredients(child) if bron is None else bron.regels(child, recipe.pk)
        kind_rekenwijze, kinderen = rekenwijze_tot_omzetting(
            child.pk,
            child.rekenwijze,
            kind_regels,
            _build_components(child, child_visited, bron, recipe.pk),
        )
        results.append(
            ComponentPayload(
                recipe_id=child.pk,
                recipe_name=child.name,
                role=comp.role,
                percentage=comp.percentage,
                amount_grams=comp.amount_grams,
                prep_time_hours=child.prep_time_hours,
                ingredients=kind_regels,
                children=kinderen,
                rekenwijze=kind_rekenwijze,
                koppel_rekenwijze=comp.rekenwijze,
            )
        )
    return tuple(results)


def rekenwijze_tot_omzetting(
    recipe_id: int,
    rekenwijze: str,
    ingredients: tuple[IngredientPayload, ...],
    components: tuple[ComponentPayload, ...],
) -> tuple[str, tuple[ComponentPayload, ...]]:
    """De rekenwijze van een deeg voor de motor; de enige plek waar hij nog wordt afgeleid.

    Met een vastgelegde rekenwijze die bij de rijen past: die, en de koppels zoals opgeslagen.
    Zonder (een recept of snapshot van vóór de vastlegging), of met een rekenwijze waar de rijen
    niet bij passen (vóór R7a viel de motor dan terug op de afleiding): de afleiding van
    ``rekenwijze.bepaal`` op dezelfde rijen, voor het deeg en zijn koppels (gelijk aan wat de
    motor vóór R7a koos). Is het deeg ook zo niet eenduidig, dan is alles leeg en rekent de
    motor zoals vóór R7a (``engine._reken_geraden``), tot de omzetting per vorm (COMMIT_R7c);
    ``recept_rekenweg meet`` telt die degen.
    """
    if rekenwijze and rijen_passen(rekenwijze, ingredients, components):
        return rekenwijze, components
    uitkomst = bepaal(
        [
            Regel(percentage=i.percentage, amount_grams=i.amount_grams, is_flour=i.is_flour)
            for i in ingredients
        ],
        [
            Koppel(
                role=c.role,
                percentage=c.percentage,
                amount_grams=c.amount_grams,
                kind_heeft_eigen_meel=any(i.is_flour for i in c.ingredients),
            )
            for c in components
        ],
    )
    if not uitkomst.eenduidig:
        logger.info("rekenwijze_geraden", extra={"recipe_id": recipe_id, "reden": uitkomst.reden})
        return "", tuple(replace(c, koppel_rekenwijze="") for c in components)
    logger.info("rekenwijze_afgeleid", extra={"recipe_id": recipe_id, "vastgelegd": rekenwijze})
    return uitkomst.recept, tuple(
        replace(c, koppel_rekenwijze=w) for c, w in zip(components, uitkomst.koppels, strict=True)
    )


def rijen_passen(
    rekenwijze: str,
    ingredients: tuple[IngredientPayload, ...],
    components: tuple[ComponentPayload, ...],
) -> bool:
    """Of de rijen bij de vastgelegde rekenwijze passen (dan rekent de motor zoals vóór R7a).

    "gram": elke regel en elk koppel een gewicht, geen basisdeeg als rest. "pct": minstens één
    percentage of een basisdeeg als rest. Een onbekende rekenwijze gaat door naar de motor, die
    hem weigert.
    """
    if rekenwijze == "gram":
        return (
            all(i.amount_grams is not None for i in ingredients)
            and all(c.amount_grams is not None for c in components)
            and not any(c.koppel_rekenwijze == "rest" for c in components)
        )
    if rekenwijze == "pct":
        return any(i.percentage for i in ingredients) or any(
            c.percentage or c.koppel_rekenwijze == "rest" for c in components
        )
    return True


# ---------------------------------------------------------------------------
# Result → dict (for API serialization)
# ---------------------------------------------------------------------------


def serialize_result(result: CalculationResult) -> dict[str, Any]:
    """Serialize a CalculationResult to a JSON-compatible dict."""
    return {
        "recipe_name": result.recipe_name,
        "tenant_slug": result.tenant_slug,
        "quantity": result.quantity,
        "piece_weight": float(result.piece_weight.quantize(_Q01, rounding=ROUND_HALF_UP)),
        "production_loss": float(result.production_loss),
        "bake_loss": float(result.bake_loss),
        "total_dough_weight": float(result.total_dough_weight),
        "total_flour_weight": float(result.total_flour_weight),
        "expected_yield": float(result.expected_yield),
        "expected_yield_per_piece": float(result.expected_yield_per_piece),
        "components": [_serialize_component(c) for c in result.components],
        "hydration": _opt_float(result.hydration),
        "percent_prefermented_flour": _opt_float(result.percent_prefermented_flour),
        "allergens": {
            "allergens": [
                {"code": a.code, "label": a.label, "sources": list(a.sources)}
                for a in result.allergens.allergens
            ],
            "missing": list(result.allergens.missing),
        },
        "nutrition_per_100g": _serialize_nutrition(result.nutrition_per_100g),
        "nutrition_per_piece": _serialize_nutrition(result.nutrition_per_piece),
        "ingredient_declaration": {
            "html": result.ingredient_declaration.html,
            "parts": list(result.ingredient_declaration.parts),
        },
        "cost": _serialize_cost(result.cost),
    }


def _serialize_component(comp: ComponentResult) -> dict[str, Any]:
    """Serialize one ComponentResult with its ingredients to a dict."""
    return {
        "recipe_name": comp.recipe_name,
        "recipe_id": comp.recipe_id,
        "role": comp.role,
        "prep_time_hours": comp.prep_time_hours,
        "ingredients": [
            {
                "ingredient_name": ir.ingredient_name,
                "ingredient_id": ir.ingredient_id,
                "percentage": _opt_float(ir.percentage),
                "grams": float(ir.grams),
                "is_flour": ir.is_flour,
                "cost_per_kg": _opt_float(ir.cost_per_kg),
                "cost": _opt_float(ir.cost),
            }
            for ir in comp.ingredients
        ],
        "hydration": _opt_float(comp.hydration),
        "parent_recipe_id": comp.parent_recipe_id,
        "depth": comp.depth,
    }


def _serialize_nutrition(nv: NutritionValues | None) -> dict[str, Any] | None:
    """Serialize NutritionValues to Big 7 dict, or None."""
    if nv is None:
        return None
    return {
        "energy_kj": float(nv.energy_kj),
        "energy_kcal": float(nv.energy_kcal),
        "fat": float(nv.fat),
        "saturated_fat": float(nv.saturated_fat),
        "carbohydrates": float(nv.carbohydrates),
        "sugars": float(nv.sugars),
        "protein": float(nv.protein),
        "salt": float(nv.salt),
        "is_complete": nv.is_complete,
        "missing_ingredients": list(nv.missing_ingredients),
    }


def _serialize_cost(cost: Any) -> dict[str, Any] | None:
    """Serialize CostReport to dict, or None."""
    if cost is None:
        return None
    return {
        "total_cost": float(cost.total_cost),
        "cost_per_piece": _opt_float(cost.cost_per_piece),
        "missing_ingredients": list(cost.missing_ingredients),
    }


def _opt_float(val: Any) -> float | None:
    """Convert Decimal|None to float|None for JSON serialization."""
    return float(val) if val is not None else None
