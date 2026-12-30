"""API view for recipe calculation by ID (GET; the screen reads the rekenblad, ADR-0027)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe
from recipes.services.calc.bereken import (
    PROEFGEWICHT,
    Batch,
    bereken,
    heeft_batch,
    stuks_van_de_batch,
)
from recipes.services.recipe_calc import (
    CalculationResult,
    NutritionalValues,
)


def _serialize_calculation_result(result: CalculationResult) -> dict[str, Any]:
    """Serialize a CalculationResult to a JSON-safe dict.

    Shared by GET calculate/<id>/ and the rekenblad (rekenblad.py), so both
    have the same response shape.

    Response shape per component:
        recipe_name, recipe_id, role, prep_time_hours, ingredients,
        hydration, parent_recipe_id, depth

    Response shape per ingredient:
        ingredient_name, ingredient_id, grams, percentage, is_flour
    """
    components = []
    for comp in result.components:
        ings = []
        for ing in comp.ingredients:
            ings.append(
                {
                    "ingredient_name": ing.ingredient_name,
                    "ingredient_id": ing.ingredient_id,
                    "grams": float(ing.grams),
                    "percentage": float(ing.percentage) if ing.percentage is not None else None,
                    "is_flour": ing.is_flour,
                    "regel_id": ing.regel_id,
                }
            )
        components.append(
            {
                "recipe_name": comp.recipe_name,
                "recipe_id": comp.recipe_id,
                "role": comp.role,
                "prep_time_hours": comp.prep_time_hours,
                "ingredients": ings,
                "hydration": float(comp.hydration) if comp.hydration is not None else None,
                "parent_recipe_id": comp.parent_recipe_id,
                "depth": comp.depth,
            }
        )

    total_formula = []
    for item in result.total_formula:
        total_formula.append(
            {
                "name": item["name"],
                "grams": float(item["grams"]),
                "percentage": float(item["percentage"]),
            }
        )

    return {
        "recipe_name": result.recipe_name,
        "quantity": result.quantity,
        "piece_weight": float(result.piece_weight),
        "production_loss": float(result.production_loss),
        "bake_loss": float(result.bake_loss),
        "total_dough_weight": float(result.total_dough_weight),
        "total_flour_weight": float(result.total_flour_weight),
        "expected_yield": float(result.expected_yield),
        "expected_yield_per_piece": float(result.expected_yield_per_piece),
        "components": components,
        "totals_per_ingredient": {k: float(v) for k, v in result.totals_per_ingredient.items()},
        # De snelle weergave toont deze getallen zoals ze zijn (R9d, slot 3: het scherm rekent
        # niet); dezelfde float-bewerking als de weergave vóór R9d, dus dezelfde afronding.
        "percentages_per_ingredient": _percentages(result),
        "loss_weight": float(result.total_dough_weight) - float(result.piece_weight),
        "total_formula": total_formula,
        "percent_prefermented_flour": (
            float(result.percent_prefermented_flour)
            if result.percent_prefermented_flour is not None
            else None
        ),
        "total_water_weight": float(result.total_water_weight),
        "total_hydration": (
            float(result.total_hydration) if result.total_hydration is not None else None
        ),
        "nutrition_per_100g": _serialize_nutrition(result.nutrition_per_100g),
        "nutrition_per_piece": _serialize_nutrition(result.nutrition_per_piece),
    }


def _percentages(result: Any) -> dict[str, float]:
    """Per ingrediënt het aandeel van het totale meel; leeg zonder meel."""
    meel = float(result.total_flour_weight)
    if meel <= 0:
        return {}
    return {k: float(v) / meel * 100 for k, v in result.totals_per_ingredient.items()}


def _serialize_nutrition(nv: object) -> dict[str, Any] | None:
    """Serialize a NutritionalValues to a JSON-safe dict, or None."""
    if nv is None:
        return None
    assert isinstance(nv, NutritionalValues)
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
        "missing_ingredients": nv.missing_ingredients,
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_calculate_by_id(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """
    Calculate recipe by ID.

    GET /recipes/api/calculate/<recipe_id>/?quantity=1

    Rekent via ``bereken`` (ADR-0028) met de opgeslagen receptgegevens.
    Returns the same shape as the POST calculate endpoint.

    When the recipe has no batch (typical for child recipes like
    voordeeg/afwerking), the endpoint calculates with a synthetic weight
    so percentages and composition structure are still available.  The
    response includes ``"scaled": false`` so the frontend knows gram
    values are not meaningful.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.select_related("tenant").get(
            pk=recipe_id, tenant=tenant, is_active=True
        )
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    scaled = heeft_batch(recipe)

    try:
        quantity = int(request.GET.get("quantity", "1"))
    except (ValueError, TypeError):
        return JsonResponse({"error": _("Ongeldige quantity")}, status=400)

    if quantity <= 0:
        return JsonResponse({"error": _("quantity moet > 0 zijn")}, status=400)

    # Zonder batch (typisch een voordeeg of afwerking): het proefgewicht, zodat de
    # percentages en de opbouw kloppen; ``scaled: false`` zegt dat de grammen niets betekenen.
    try:
        result = (
            stuks_van_de_batch(recipe, quantity) if scaled else bereken(recipe, Batch(PROEFGEWICHT))
        )
    except ValueError as e:
        return JsonResponse({"error": str(e)}, status=400)

    data = _serialize_calculation_result(result)
    data["scaled"] = scaled
    return JsonResponse(data)
