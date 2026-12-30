"""POST /recipes/api/recipes/<id>/eenheden/: in welke eenheid de bakker typt (g of kg).

Een manier van typen, geen receptwijziging: werkt direct, ook buiten een proef
(``recipes/services/recept_eenheid.py``).
"""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe
from recipes.services.recept_eenheid import zet_eenheden, zet_proef_eenheden
from recipes.views.utils import first_serializer_error


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_eenheden_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Body: {"standaard": "kg", "regels": {"12": "g"}}. Geeft de opgeslagen keuze terug."""
    from recipes.serializers import RecipeEenhedenSerializer

    tenant = request.tenant  # type: ignore[attr-defined]
    recipe = Recipe.objects.filter(pk=recipe_id, tenant=tenant, is_active=True).first()
    if recipe is None:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RecipeEenhedenSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    gegevens = serializer.validated_data
    try:
        if "versie" in gegevens:
            # In een proef: alleen die proef (eindproef 9 dec, de productowner "1a").
            versie = recipe.versions.filter(pk=gegevens["versie"]).first()
            if versie is None:
                return JsonResponse({"error": "Not found"}, status=404)
            eenheden = zet_proef_eenheden(
                versie,
                standaard=gegevens["standaard"],
                regels=gegevens["regels"],
                actor=request.user,
                request=request,
            )
        else:
            eenheden = zet_eenheden(
                recipe,
                standaard=gegevens["standaard"],
                regels=gegevens["regels"],
                actor=request.user,
                request=request,
            )
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"eenheden": eenheden})
