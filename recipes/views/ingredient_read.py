"""
API views for ingredient querying and detail retrieval.

Provides autocomplete, list, and detail endpoints for ingredients.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from django.db.models import QuerySet

from django.contrib.auth.decorators import login_required
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.constants import IngredientCategory, guess_category
from recipes.models import (
    Ingredient,
    IngredientChangeLog,
    Recipe,
    RecipeIngredient,
)
from recipes.views.ingredient_crud import _nutrition_response


def _get_category_display(category: str) -> str:
    """Get display name for a category."""
    display_map = {
        IngredientCategory.BLOEM: "BLOEM",
        IngredientCategory.VLOEISTOF: "VLOEISTOF",
        IngredientCategory.VET: "VET",
        IngredientCategory.ZOUT: "ZOUT",
        IngredientCategory.GIST_DESEM: "DESEM/GIST",
        IngredientCategory.OVERIG: "OVERIG",
    }
    return display_map.get(category, "OVERIG")


def _rank_ingredient_matches(
    queryset: QuerySet[Ingredient],
    query: str,
    limit: int = 6,
) -> QuerySet[Ingredient]:
    """Rank ingredients: prefix match > recently used > alphabetical."""
    return queryset.annotate(
        prefix_match=Case(
            When(name__istartswith=query, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("prefix_match", F("last_used_at").desc(nulls_last=True), "name")[:limit]


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def ingredient_autocomplete(request: HttpRequest) -> JsonResponse:
    """
    Autocomplete endpoint for ingredients.

    GET /recipes/api/ingredients/?q=tarwe

    Returns up to 6 matching ingredients with smart ranking:
    - Prefix matches first
    - Recently used ingredients ranked higher
    - Alphabetical fallback

    If no exact match and query >= 2 chars, includes a "new ingredient" suggestion.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    query = request.GET.get("q", "").strip()

    if not query:
        return JsonResponse([], safe=False)

    qs = _rank_ingredient_matches(
        Ingredient.objects.filter(tenant=tenant, name__icontains=query, is_active=True),
        query,
        limit=6,
    )

    results: list[dict[str, Any]] = [
        {
            "id": ing.id,
            "name": ing.name,
            "category": ing.category,
            "category_display": _get_category_display(ing.category),
            "allergens": ing.allergens,
            "cost_per_kg": str(ing.cost_per_kg) if ing.cost_per_kg is not None else None,
        }
        for ing in qs
    ]

    # Check if exact match exists
    exact_match = any(str(r.get("name", "")).lower() == query.lower() for r in results)

    # Add "new ingredient" suggestion if no exact match and query >= 2 chars
    if not exact_match and len(query) >= 2:
        suggested_category = guess_category(query)
        results.append(
            {
                "id": None,
                "name": query,
                "is_new": True,
                "suggested_category": suggested_category,
                "allergens": [],
                "cost_per_kg": None,
            }
        )

    return JsonResponse(results, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def ingredient_or_recipe_autocomplete(request: HttpRequest) -> JsonResponse:
    """
    Combined autocomplete for ingredients AND recipes.

    GET /recipes/api/autocomplete/?q=rogge

    Returns up to 10 results: ingredients first, then recipes.
    Each result has a "type" field: "ingredient" or "recipe".

    This is used in the wizard when an ingredient can be linked to a recipe.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    query = request.GET.get("q", "").strip()

    if not query:
        return JsonResponse([], safe=False)

    results: list[dict[str, Any]] = []

    # Search ingredients (up to 5)
    ingredient_qs = _rank_ingredient_matches(
        Ingredient.objects.filter(tenant=tenant, name__icontains=query, is_active=True),
        query,
        limit=5,
    )

    for ing in ingredient_qs:
        results.append(
            {
                "id": ing.id,
                "name": ing.name,
                "type": "ingredient",
                "category": ing.category,
                "category_display": _get_category_display(ing.category),
                # Receptscherm (R5): een gekozen ingrediënt brengt zijn allergenen meteen mee,
                # zodat het gevolgkader "+ sesam" kan melden vóór opslaan. Veld op het model,
                # geen extra query.
                "allergens": ing.allergens,
            }
        )

    # Search recipes (up to 5)
    recipe_qs = (
        Recipe.objects.filter(
            tenant=tenant,
            name__icontains=query,
            is_active=True,
        )
        .annotate(
            prefix_match=Case(
                When(name__istartswith=query, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            ),
            ingredient_count=Count("recipe_ingredients"),
        )
        .order_by("prefix_match", "name")[:5]
    )

    for recipe in recipe_qs:
        results.append(
            {
                "id": recipe.id,
                "name": recipe.name,
                "type": "recipe",
                "prep_time_hours": recipe.prep_time_hours,
                "ingredient_count": recipe.ingredient_count,
            }
        )

    # Check if exact match exists among ingredients
    exact_match = any(
        str(r.get("name", "")).lower() == query.lower() and r.get("type") == "ingredient"
        for r in results
    )

    # Add "new ingredient" suggestion if no exact match and query >= 2 chars
    if not exact_match and len(query) >= 2:
        suggested_category = guess_category(query)
        results.append(
            {
                "id": None,
                "name": query,
                "type": "ingredient",
                "is_new": True,
                "suggested_category": suggested_category,
            }
        )

    return JsonResponse(results, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def ingredient_list_api(request: HttpRequest) -> JsonResponse:
    """
    List all active ingredients for the tenant.

    GET /recipes/api/ingredients/list/
    GET /recipes/api/ingredients/list/?q=bloem&category=bloem

    Returns ingredients with allergens, cost, and usage count.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    ingredients = (
        Ingredient.objects.filter(tenant=tenant, is_active=True)
        .annotate(usage_count=Count("recipe_usages"))
        .order_by("name")
    )

    q = request.GET.get("q", "").strip()
    if q:
        ingredients = ingredients.filter(name__icontains=q)

    category = request.GET.get("category", "").strip()
    if category:
        ingredients = ingredients.filter(category=category)

    results: list[dict[str, Any]] = [
        {
            "id": ing.id,
            "name": ing.name,
            "category": ing.category,
            "allergens": ing.allergens,
            "cost_per_kg": str(ing.cost_per_kg) if ing.cost_per_kg is not None else None,
            "usage_count": ing.usage_count,
        }
        for ing in ingredients
    ]

    return JsonResponse(results, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def ingredient_detail_api(request: HttpRequest, ingredient_id: int) -> JsonResponse:
    """
    Detail endpoint for a single ingredient.

    GET /recipes/api/ingredients/<id>/detail/

    Returns ingredient data, recipe usage, and changelog.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        ingredient = Ingredient.objects.get(pk=ingredient_id, tenant=tenant)
    except Ingredient.DoesNotExist:
        return JsonResponse({"error": "Ingredient not found"}, status=404)

    # Recipe usage (deduplicated)
    usages = (
        RecipeIngredient.objects.filter(
            ingredient_id=ingredient_id,
            recipe__is_active=True,
            recipe__tenant=tenant,
        )
        .select_related("recipe")
        .values_list("recipe__id", "recipe__name")
        .distinct()
    )
    used_in_recipes = [{"id": rid, "name": rname} for rid, rname in usages]

    # Changelog (last 10)
    # Een levering tegen dezelfde prijs logt alleen de herkomst; dat is geen wijziging om te tonen.
    entries = (
        IngredientChangeLog.objects.filter(ingredient=ingredient)
        .filter(~Q(changes__has_key="herkomst") | Q(changes__has_key="cost_per_kg"))
        .select_related("user")[:10]
    )
    changelog = [
        {
            "action": entry.action,
            "changes": entry.changes,
            "user_name": entry.user.get_full_name() or entry.user.username if entry.user else None,
            "created_at": entry.created_at.isoformat(),
        }
        for entry in entries
    ]

    return JsonResponse(
        {
            "id": ingredient.id,
            "name": ingredient.name,
            "category": ingredient.category,
            "unit": ingredient.unit,
            "allergens": ingredient.allergens,
            "allergen_free": ingredient.allergen_free,
            # Onbevestigd is nooit "allergeenvrij" in beeld (klikproef 9 dec, ronde 2).
            "allergenen_onbevestigd": ingredient.allergenen_onbevestigd,
            "cost_per_kg": (
                str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None
            ),
            **_nutrition_response(ingredient),
            "usage_count": len(used_in_recipes),
            "used_in_recipes": used_in_recipes,
            "active_recipe_count": len(used_in_recipes),
            "changelog": changelog,
            "created_at": ingredient.created_at.isoformat(),
            "updated_at": ingredient.updated_at.isoformat(),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def ingredient_voorstel(request: HttpRequest) -> JsonResponse:
    """
    Voorstel voor een nieuw ingrediënt: wat het systeem uit de naam herkent.

    GET /recipes/api/ingredients/voorstel/?name=Manitoba+bloem
    Alleen lezen; maakt niets aan. Zie ``recipes.services.ingredient_voorstel``.
    """
    from recipes.serializers import IngredientVoorstelQuerySerializer
    from recipes.services.ingredient_voorstel import maak_voorstel

    tenant = request.tenant  # type: ignore[attr-defined]
    query = IngredientVoorstelQuerySerializer(data=request.GET)
    query.is_valid(raise_exception=True)
    return JsonResponse(maak_voorstel(tenant, query.validated_data["name"]))
