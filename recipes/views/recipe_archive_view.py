"""API views for recipe duplicate and archive.

Split uit het voormalige recipe_crud.py per CLAUDE.md file-size rule.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_duplicate(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Duplicate a recipe with all its ingredients and compositions.

    POST /recipes/api/recipes/<id>/duplicate/
    """
    from recipes.services.recipe_duplicate import duplicate_recipe

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        original = Recipe.objects.prefetch_related(
            "recipe_ingredients__ingredient",
            "components__child_recipe",
            "preparation_steps",
        ).get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    new_recipe = duplicate_recipe(original, tenant)

    return JsonResponse(
        {
            "id": new_recipe.id,
            "name": new_recipe.name,
            # Het detail-scherm is sinds Fase 2 de voordeur (/recipes/<id>/).
            "redirect_url": reverse("recipes:recipe_detail", args=[new_recipe.id]),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_variant_maken_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Nieuw recept met dit recept als basisdeeg ("Variant maken", besluit productowner 7 dec 2026).

    POST /recipes/api/recipes/<id>/variant-maken/
    """
    from recipes.services.variant_maken import maak_variant

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        bron = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    try:
        variant = maak_variant(bron, tenant, actor=request.user, request=request)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    return JsonResponse(
        {
            "id": variant.id,
            "name": variant.name,
            # Het scherm opent de variant meteen om te wijzigen (naam en extra's).
            "redirect_url": reverse("recipes:recipe_detail", args=[variant.id]) + "?variant=nieuw",
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_archive_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Archive a recipe (set is_active=False) via JSON API.

    POST /recipes/api/recipes/<id>/archive/
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    recipe.is_active = False
    recipe.save(update_fields=["is_active", "updated_at"])

    return JsonResponse({"id": recipe.id, "name": recipe.name})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_verwijder_leeg_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Verwijder een leeg, ongebruikt recept definitief (los subrecept uit de kiezer).

    POST /recipes/api/recipes/<id>/verwijder-leeg/ ; 409 als het recept inhoud of gebruik heeft.
    """
    from django.core.exceptions import ValidationError

    from recipes.services.recept_leeg_verwijderen import verwijder_leeg_recept

    tenant = request.tenant  # type: ignore[attr-defined]
    recipe = Recipe.objects.filter(pk=recipe_id, tenant=tenant).first()
    if recipe is None:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    try:
        verwijder_leeg_recept(recipe, actor=request.user, request=request)
    except ValidationError as exc:
        return JsonResponse({"error": " ".join(exc.messages)}, status=409)
    return JsonResponse({"id": recipe_id})
