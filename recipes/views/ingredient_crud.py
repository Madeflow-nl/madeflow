"""
API views for ingredient creation, update, and archival.

Provides CRUD endpoints (minus read) for ingredients.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Ingredient


def _nutrition_response(ingredient: Ingredient) -> dict[str, str | None]:
    """Return the 7 nutrition fields as a dict for JSON serialization."""
    from recipes.nutrition_data import NUTRITION_FIELDS

    return {
        field: str(getattr(ingredient, field)) if getattr(ingredient, field) is not None else None
        for field in NUTRITION_FIELDS
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def ingredient_create(request: HttpRequest) -> JsonResponse:
    """
    Create a new ingredient.

    POST /recipes/api/ingredients/create/
    Body: {"name": "Kamutmeel", "category": "bloem"}

    Returns existing ingredient if name already exists (case-insensitive).
    Een gekozen categorie (anders dan "overig") wint; anders raadt guess_category() uit de naam.
    """
    from recipes.serializers import IngredientCreateSerializer
    from recipes.services.ingredient_crud import NUTRITION_FIELDS, create_ingredient

    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = IngredientCreateSerializer(data=data)
    if not serializer.is_valid():
        first_error = next(
            (str(msgs[0]) for msgs in serializer.errors.values() if isinstance(msgs, list)),
            _("Ongeldige invoer"),
        )
        return JsonResponse({"error": first_error}, status=400)

    vd = serializer.validated_data

    nutrition: dict[str, Any] = {
        field: vd[field] for field in NUTRITION_FIELDS if vd.get(field) is not None
    }

    ingredient, extras = create_ingredient(
        tenant=tenant,
        name=vd["name"],
        category=vd.get("category"),
        allergens=vd.get("allergens") or None,
        cost_per_kg=vd.get("cost_per_kg"),
        nutrition=nutrition or None,
        allergen_free=vd["allergen_free"],
        # Zelf getypte allergenen op de ingrediëntenpagina zijn al bekeken; de modal stuurt het
        # vlaggetje expliciet mee (False: nog open, dan telt "bevat geen allergenen" niet).
        allergens_confirmed=vd.get("allergens_bevestigd", True if vd.get("allergens") else None),
        category_chosen=vd["categorie_gekozen"],
        auto_allergens_enabled=vd["auto_allergenen"],
        auto_nutrition_enabled=vd["auto_voeding"],
        user=request.user,
    )

    # Een gearchiveerd ingrediënt bezet zijn naam: niet stil het gearchiveerde teruggeven (de regel
    # zou eraan koppelen), maar een gewone melding (klikronde productowner 8 dec 2026, punt 5).
    if extras.get("existing") and not ingredient.is_active:
        return JsonResponse(
            {
                "error": _(
                    "Er is een gearchiveerd ingrediënt met de naam %(naam)s. Kies een andere naam."
                )
                % {"naam": ingredient.name}
            },
            status=400,
        )

    status_code = 200 if extras.get("existing") else 201
    return JsonResponse(
        {
            "id": ingredient.id,
            "name": ingredient.name,
            "category": ingredient.category,
            "allergens": ingredient.allergens,
            "cost_per_kg": (
                str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None
            ),
            "allergen_free": ingredient.allergen_free,
            "allergenen_onbevestigd": ingredient.allergenen_onbevestigd,
            "auto_allergens": extras.get("auto_allergens", []),
            "auto_nutrition": extras.get("auto_nutrition", False),
            **_nutrition_response(ingredient),
        },
        status=status_code,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def ingredient_update_api(request: HttpRequest, ingredient_id: int) -> JsonResponse:
    """
    Update name, category, allergens and/or cost_per_kg for an ingredient.

    POST /recipes/api/ingredients/<id>/update/
    Body: {"name": "Speltbloem", "category": "bloem", "allergens": ["gluten"], "cost_per_kg": "4.50"}
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    from recipes.serializers import IngredientUpdateSerializer
    from recipes.services.ingredient_crud import update_ingredient

    try:
        ingredient = Ingredient.objects.get(pk=ingredient_id, tenant=tenant, is_active=True)
    except Ingredient.DoesNotExist:
        return JsonResponse({"error": "Ingredient not found"}, status=404)

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = IngredientUpdateSerializer(data=data)
    if not serializer.is_valid():
        first_error = next(
            (str(msgs[0]) for msgs in serializer.errors.values() if isinstance(msgs, list)),
            _("Ongeldige invoer"),
        )
        return JsonResponse({"error": first_error}, status=400)

    vd = serializer.validated_data

    # Build typed kwargs from validated_data. Only pass fields that were
    # in the request so the service can distinguish "not provided" from
    # "explicitly null" for nullable fields like cost_per_kg.
    from recipes.services.ingredient_crud import NUTRITION_FIELDS

    kwargs: dict[str, Any] = {}
    for field in (
        "name",
        "category",
        "unit",
        "allergens",
        "cost_per_kg",
        "allergen_free",
        "allergens_bevestigd",
    ):
        if field in vd:
            kwargs[field] = vd[field]

    nutrition_data = {f: vd[f] for f in NUTRITION_FIELDS if f in vd}
    if nutrition_data:
        kwargs["nutrition"] = nutrition_data

    try:
        update_ingredient(ingredient, tenant, **kwargs, user=request.user)
    except ValueError as e:
        return JsonResponse({"error": str(e)}, status=400)

    return JsonResponse(
        {
            "id": ingredient.id,
            "name": ingredient.name,
            "category": ingredient.category,
            "allergens": ingredient.allergens,
            "cost_per_kg": (
                str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None
            ),
            "allergen_free": ingredient.allergen_free,
            "allergenen_onbevestigd": ingredient.allergenen_onbevestigd,
            **_nutrition_response(ingredient),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def ingredient_archive_api(request: HttpRequest, ingredient_id: int) -> JsonResponse:
    """
    Archive an ingredient (set is_active=False).

    POST /recipes/api/ingredients/<id>/archive/

    Returns: {"id": ..., "name": ..., "active_recipe_count": ...}
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    from recipes.services.ingredient_crud import archive_ingredient

    try:
        ingredient = Ingredient.objects.get(pk=ingredient_id, tenant=tenant, is_active=True)
    except Ingredient.DoesNotExist:
        return JsonResponse({"error": "Ingredient not found"}, status=404)

    active_recipe_count = archive_ingredient(ingredient, user=request.user)

    return JsonResponse(
        {
            "id": ingredient.id,
            "name": ingredient.name,
            "active_recipe_count": active_recipe_count,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def mark_allergen_free_api(request: HttpRequest) -> JsonResponse:
    """
    Markeer ingredienten als 'gecontroleerd allergeen-vrij'.

    POST /recipes/api/ingredients/mark-allergen-free/
    Body: {"ingredient_ids": [1, 2, 3]}

    Fail-safe in de service: alleen regels zonder allergenen worden gemarkeerd.
    Returns: {"marked": <aantal>}
    """
    from recipes.serializers import MarkAllergenFreeSerializer
    from recipes.services.ingredient_crud import mark_ingredients_allergen_free

    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = MarkAllergenFreeSerializer(data=data)
    if not serializer.is_valid():
        first_error = next(
            (str(msgs[0]) for msgs in serializer.errors.values() if isinstance(msgs, list)),
            _("Ongeldige invoer"),
        )
        return JsonResponse({"error": first_error}, status=400)

    marked = mark_ingredients_allergen_free(
        tenant, serializer.validated_data["ingredient_ids"], user=request.user
    )
    return JsonResponse({"marked": marked})
