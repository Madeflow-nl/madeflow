"""API views for recipe sync and category operations."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe, RecipeCategory
from recipes.views.utils import first_serializer_error

if TYPE_CHECKING:
    from core.models import Tenant


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def recipe_sync_all_products(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """
    Sync recipe data to all linked products.

    POST /recipes/api/recipes/<id>/sync-all-products/

    Syncs ingredients_text, allergens, and Big-7 nutrition to every Product
    linked to this recipe, then marks related alerts as read.

    Returns: {"synced_count": 3, "products": ["Croissant", "Mini croissant", ...]}
    """
    from alerts.services import AlertService
    from recipes.services.sync_products import sync_recipe_to_products

    tenant: Tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    with transaction.atomic():
        result = sync_recipe_to_products(recipe)
        AlertService.mark_related_read(tenant, "recipe", recipe.pk)

    return JsonResponse(
        {
            "synced_count": result.synced_count,
            "products": result.product_names,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_change_category(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """
    Change a recipe's category.

    POST /recipes/api/recipes/<id>/category/
    Body: {"category_id": 3}  (or null to remove category)

    Returns: {"id": 1, "category_name": "Brood", "category_color": "#5a8a4a"}
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    from recipes.serializers import RecipeCategoryChangeSerializer

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = RecipeCategoryChangeSerializer(data=data)
    if not serializer.is_valid():
        first_error = first_serializer_error(serializer.errors)
        return JsonResponse({"error": first_error}, status=400)

    category_id = serializer.validated_data.get("category_id")
    if category_id:
        cat = RecipeCategory.objects.filter(pk=category_id, tenant=tenant).first()
        if not cat:
            return JsonResponse({"error": "Category not found"}, status=404)
        recipe.category = cat
    else:
        recipe.category = None

    recipe.save(update_fields=["category", "updated_at"])

    return JsonResponse(
        {
            "id": recipe.id,
            "category_name": recipe.category.name if recipe.category else None,
            "category_color": recipe.category.color if recipe.category else None,
            # Het receptscherm houdt hiermee zijn opslag-tijd bij (oranje 10 dec, 12).
            "updated_at": recipe.updated_at.isoformat(),
        }
    )
