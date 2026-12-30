"""API views voor in-place basisdeeg link/ontkoppel (COMMIT_7, spoor 2).

Hangt de bestaande, geteste service `link_basisdeeg`/`ontkoppel_basisdeeg` aan
twee POST-endpoints. Buitendeur = serializer (nette 400); de service blijft het
fail-closed vangnet (ADR-0002). Volgt het function-view-patroon van de andere
recept-endpoints (`recipe_sync.py`): expliciete auth via decorators i.p.v. een
DRF APIView.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe
from recipes.serializers import BasisdeegLinkSerializer
from recipes.services.recipe_basisdeeg import convert_to_variant, ontkoppel_basisdeeg
from recipes.views.utils import first_serializer_error

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def recipe_link_basisdeeg(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Koppel een bestaand recept als variant van een bron-deeg.

    POST /recipes/api/recipes/<id>/link-basisdeeg/
    Body: {"source_recipe_id": 5, "mode": "rest_gewicht"|"percentage", "percentage": "90"}
    """
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = BasisdeegLinkSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)

    vd = serializer.validated_data
    try:
        source = Recipe.objects.get(pk=vd["source_recipe_id"], tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": _("Bron-recept niet gevonden")}, status=404)

    if vd.get("alleen_plan"):
        return _plan_antwoord(recipe, source)
    # "Variant van bestaand deeg": het eigen deeg dat de bron levert wordt gestript en
    # alleen de echte extra's blijven (anti-dubbeltel), dan komt de rest-gewicht-koppeling.
    # vd["mode"]/vd["percentage"] zijn hier niet meer relevant: een variant is altijd
    # rest-gewicht (de bron levert het hele deeg).
    try:
        resultaat = convert_to_variant(recipe=recipe, source_recipe=source, user=request.user)
    except ValidationError as e:
        return JsonResponse({"error": e.messages[0] if e.messages else str(e)}, status=400)
    except Exception:
        logger.exception("Unexpected error in recipe_link_basisdeeg")
        return JsonResponse({"error": _("Koppelen mislukt")}, status=500)

    return JsonResponse(
        {
            "id": recipe.id,
            "name": recipe.name,
            "source_recipe": source.name,
            # Wat er met de eigen regels gebeurde, zodat het scherm het kan melden.
            "gebleven": list(resultaat.gebleven),
            "vervallen": list(resultaat.vervallen),
        }
    )


def _plan_antwoord(recipe: Recipe, source: Recipe) -> JsonResponse:
    """De melding vóór koppelen (R13a): wat weggaat en blijft; schrijft niets."""
    from recipes.services.basisdeeg_plan import plan_koppelen

    try:
        plan = plan_koppelen(recipe, source)
    except ValidationError as e:
        return JsonResponse({"error": e.messages[0] if e.messages else str(e)}, status=400)
    return JsonResponse({"id": recipe.id, "plan": plan.als_json()})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def recipe_ontkoppel_basisdeeg(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Ontkoppel het basisdeeg en materialiseer de bron-ingredienten als eigen rijen.

    POST /recipes/api/recipes/<id>/ontkoppel-basisdeeg/
    """
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    try:
        ontkoppel_basisdeeg(recipe=recipe, user=request.user)
    except ValidationError as e:
        return JsonResponse({"error": e.messages[0] if e.messages else str(e)}, status=400)
    except Exception:
        logger.exception("Unexpected error in recipe_ontkoppel_basisdeeg")
        return JsonResponse({"error": _("Ontkoppelen mislukt")}, status=500)

    return JsonResponse({"id": recipe.id, "name": recipe.name})
