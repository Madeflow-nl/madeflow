"""
API views for RecipeCategory management.

Provides list, detail, create, update, and delete endpoints for recipe categories.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import RecipeCategory


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def category_list_api(request: HttpRequest) -> JsonResponse:
    """
    List all recipe categories for the tenant.

    GET /recipes/api/categories/

    Returns categories with recipe_count (active recipes only).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    categories = (
        RecipeCategory.objects.filter(tenant=tenant)
        .annotate(
            recipe_count=Count(
                "recipes",
                filter=Q(recipes__is_active=True),
            )
        )
        .order_by("display_order", "name")
    )

    results: list[dict[str, Any]] = [
        {
            "id": cat.id,
            "name": cat.name,
            "color": cat.color,
            "display_order": cat.display_order,
            "recipe_count": cat.recipe_count,
        }
        for cat in categories
    ]

    return JsonResponse(results, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def category_detail_api(request: HttpRequest, pk: int) -> JsonResponse:
    """
    Detail endpoint for a single recipe category.

    GET /recipes/api/categories/<id>/detail/

    Returns category data with linked active recipes.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        category = RecipeCategory.objects.get(pk=pk, tenant=tenant)
    except RecipeCategory.DoesNotExist:
        return JsonResponse({"error": _("Categorie niet gevonden")}, status=404)

    recipes = category.recipes.filter(is_active=True).order_by("name").values("id", "name")

    return JsonResponse(
        {
            "id": category.id,
            "name": category.name,
            "color": category.color,
            "display_order": category.display_order,
            "recipes": list(recipes),
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def category_create_api(request: HttpRequest) -> JsonResponse:
    """
    Create a new recipe category.

    POST /recipes/api/categories/create/
    Body: {"name": "Brood", "color": "#e74c3c", "display_order": 1}
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    from recipes.serializers import CategoryCreateSerializer

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = CategoryCreateSerializer(data=data)
    if not serializer.is_valid():
        first_error = next(
            (str(msgs[0]) for msgs in serializer.errors.values() if isinstance(msgs, list)),
            _("Ongeldige invoer"),
        )
        return JsonResponse({"error": first_error}, status=400)

    vd = serializer.validated_data
    name = vd["name"]

    if RecipeCategory.objects.filter(tenant=tenant, name__iexact=name).exists():
        return JsonResponse({"error": _("Er bestaat al een categorie met deze naam")}, status=400)

    category = RecipeCategory.objects.create(
        tenant=tenant,
        name=name,
        color=vd.get("color", "#9a8d7e"),
        display_order=vd.get("display_order", 0),
    )

    return JsonResponse(
        {
            "id": category.id,
            "name": category.name,
            "color": category.color,
            "display_order": category.display_order,
        },
        status=201,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def category_update_api(request: HttpRequest, pk: int) -> JsonResponse:
    """
    Update a recipe category.

    POST /recipes/api/categories/<id>/update/
    Body: {"name": "Gebak", "color": "#3498db", "display_order": 2}
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        category = RecipeCategory.objects.get(pk=pk, tenant=tenant)
    except RecipeCategory.DoesNotExist:
        return JsonResponse({"error": _("Categorie niet gevonden")}, status=404)

    from recipes.serializers import CategoryUpdateSerializer

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = CategoryUpdateSerializer(data=data)
    if not serializer.is_valid():
        first_error = next(
            (str(msgs[0]) for msgs in serializer.errors.values() if isinstance(msgs, list)),
            _("Ongeldige invoer"),
        )
        return JsonResponse({"error": first_error}, status=400)

    vd = serializer.validated_data
    update_fields: list[str] = []

    if "name" in vd:
        name = vd["name"]
        if RecipeCategory.objects.filter(tenant=tenant, name__iexact=name).exclude(pk=pk).exists():
            return JsonResponse(
                {"error": _("Er bestaat al een categorie met deze naam")}, status=400
            )
        category.name = name
        update_fields.append("name")

    if "color" in vd:
        category.color = vd["color"].strip()
        update_fields.append("color")

    if "display_order" in vd:
        category.display_order = vd["display_order"]
        update_fields.append("display_order")

    if update_fields:
        category.save(update_fields=update_fields)

    return JsonResponse(
        {
            "id": category.id,
            "name": category.name,
            "color": category.color,
            "display_order": category.display_order,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def category_delete_api(request: HttpRequest, pk: int) -> JsonResponse:
    """
    Delete a recipe category.

    POST /recipes/api/categories/<id>/delete/

    Blocked (409) if active recipes are linked. Otherwise deletes.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        category = RecipeCategory.objects.get(pk=pk, tenant=tenant)
    except RecipeCategory.DoesNotExist:
        return JsonResponse({"error": _("Categorie niet gevonden")}, status=404)

    recipe_count = category.recipes.filter(is_active=True).count()

    if recipe_count > 0:
        return JsonResponse(
            {
                "error": _("Kan niet verwijderen: %(aantal)s actief(ve) recept(en) gekoppeld")
                % {"aantal": recipe_count},
                "recipe_count": recipe_count,
            },
            status=409,
        )

    category.delete()

    return JsonResponse({"ok": True})
