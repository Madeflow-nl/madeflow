"""API views for recipe update endpoints.

Endpoints (het oude `update/`, full replace, is weg: COMMIT_15 van
PLAN_RECEPT_EEN_REKENBRON):
- `recipe_opslaan_api` (R12a) — structuur en productie samen, in één transactie
- `recipe_structure_update_api` en `recipe_production_update_api` — doorgevers naar dezelfde
  service met één deel (R12b), tot hun laatste aanroeper weg is (R9)

Split uit het voormalige recipe_crud.py per CLAUDE.md file-size rule.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Ingredient, Recipe
from recipes.services.recipe_create import CircularReferenceError, RecipeNestingTooDeepError
from recipes.views.recipe_crud_helpers import _parse_components, _parse_ingredients
from recipes.views.utils import first_serializer_error

logger = get_logger(__name__)


def _notities(vd: dict[str, Any], data: dict[str, Any], recipe: Recipe) -> str:
    """Niet meegestuurd (het receptscherm heeft geen notitieveld) = de notities laten staan."""
    return str(vd["notes"]) if "notes" in data else recipe.notes


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def recipe_structure_update_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Doorgever tot R9; geen eigen regels: ``sla_recept_op`` met alleen de structuur.

    POST /recipes/api/recipes/<id>/structure-update/
    """
    return _doorgever(request, recipe_id, "structuur")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def recipe_production_update_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Doorgever tot R9; geen eigen regels: ``sla_recept_op`` met alleen de productie.

    POST /recipes/api/recipes/<id>/production-update/. Zonder stale-write-guard, zoals dit
    endpoint altijd was: het geldt als geladen op de stand van nu.
    """
    return _doorgever(request, recipe_id, "productie")


def _doorgever(request: HttpRequest, recipe_id: int, deel: str) -> JsonResponse:
    """Eén deel door dezelfde opslag als ``opslaan/`` (één transactie per verzoek)."""
    from recipes.services.recept_opslaan import Verouderd, sla_recept_op

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    invoer, fout = opslag_delen({deel: data}, recipe)
    if fout is not None:
        return fout
    assert invoer is not None
    if invoer["loaded_updated_at"] is None:
        invoer["loaded_updated_at"] = recipe.updated_at
    # Een leeg verlies liet dit endpoint altijd met rust; "volg standaard" kent alleen opslaan/.
    invoer["verlies_standaard"] = (False, False)
    try:
        recipe = sla_recept_op(recipe, tenant, actor=request.user, request=request, **invoer)
    except Verouderd as exc:
        return JsonResponse({"error": " ".join(exc.messages), "code": "stale_write"}, status=409)
    except Exception as exc:  # noqa: BLE001 - vertaald naar een antwoord, onbekend = 500
        return opslagfout(exc, f"recipe_{deel}_update_api")
    _meld_verouderde_producten(recipe, tenant)
    return JsonResponse(
        {
            "id": recipe.id,
            "name": recipe.name,
            "updated_at": recipe.updated_at.isoformat(),
            "default_quantity": recipe.default_quantity,
            "batch_g": str(recipe.batch_g) if recipe.batch_g else None,
            "production_loss": (str(recipe.production_loss) if recipe.production_loss else None),
            "bake_loss": str(recipe.bake_loss) if recipe.bake_loss else None,
        }
    )


def _meld_verouderde_producten(recipe: Recipe, tenant: Any) -> None:
    from recipes.services.sync_detection import meld_verouderde_producten

    meld_verouderde_producten(recipe, tenant)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def recipe_opslaan_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Bewaar structuur en productie samen (R12a): ``POST /recipes/api/recipes/<id>/opslaan/``.

    Body zoals het voorbeeld: ``{"structuur": ..., "productie": ...}``; gesloten lijst
    (``RecipeOpslaanSerializer``). Weigert een deel, dan is niets bewaard (400). Of
    ``{"wijzigingen": [...], "loaded_updated_at": ...}`` (R9b1, ``recept_getypt``).
    """
    from recipes.services.recept_opslaan import Verouderd, sla_recept_op

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if isinstance(data, dict) and "wijzigingen" in data:
        return _opslaan_getypt(request, recipe, tenant, data)
    invoer, fout_antwoord = _opslaan_invoer(data, recipe)
    if fout_antwoord is not None:
        return fout_antwoord
    assert invoer is not None
    try:
        recipe = sla_recept_op(recipe, tenant, actor=request.user, request=request, **invoer)
    except Verouderd as exc:
        return JsonResponse({"error": " ".join(exc.messages), "code": "stale_write"}, status=409)
    except Exception as exc:  # noqa: BLE001 - vertaald naar een antwoord, onbekend = 500
        return opslagfout(exc, "recipe_opslaan_api")
    _meld_verouderde_producten(recipe, tenant)
    return JsonResponse(
        {"id": recipe.id, "name": recipe.name, "updated_at": recipe.updated_at.isoformat()}
    )


def _opslaan_getypt(
    request: HttpRequest, recipe: Recipe, tenant: Any, data: dict[str, Any]
) -> JsonResponse:
    """Opslaan met getypte wijzigingen (R9b1): dezelfde antwoorden als de oude invoer."""
    from recipes.serializers import WijzigingenSerializer
    from recipes.services.recept_getypt import sla_getypt_op
    from recipes.services.recept_opslaan import Verouderd

    serializer = WijzigingenSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    vd = serializer.validated_data
    try:
        recipe = sla_getypt_op(
            recipe,
            tenant,
            vd["wijzigingen"],
            loaded_updated_at=vd["loaded_updated_at"],
            kop=dict(vd.get("kop") or {}),
            actor=request.user,
            request=request,
        )
    except Verouderd as exc:
        return JsonResponse({"error": " ".join(exc.messages), "code": "stale_write"}, status=409)
    except Exception as exc:  # noqa: BLE001 - vertaald naar een antwoord, onbekend = 500
        return opslagfout(exc, "recipe_opslaan_api")
    if vd["wijzigingen"]:
        _meld_verouderde_producten(recipe, tenant)  # de kop raakt geen product
    return JsonResponse(
        {"id": recipe.id, "name": recipe.name, "updated_at": recipe.updated_at.isoformat()}
    )


def _opslaan_invoer(data: Any, recipe: Recipe) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """De argumenten voor ``sla_recept_op`` uit de body (gesloten lijst, R12a)."""
    from recipes.serializers import RecipeOpslaanSerializer

    if not isinstance(data, dict):
        return None, JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RecipeOpslaanSerializer(data=data)
    if not serializer.is_valid():
        return None, JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    invoer, fout = opslag_delen(data, recipe)
    if invoer is not None and invoer["loaded_updated_at"] is None:
        invoer["loaded_updated_at"] = serializer.validated_data.get("loaded_updated_at")
    return invoer, fout


def opslag_delen(
    data: dict[str, Any], recipe: Recipe
) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """De delen voor ``sla_recept_op`` uit ``{"structuur": ..., "productie": ...}``.

    Gedeeld door opslaan, de doorgevers en het voorbeeld (``recipe_rekenblad_view``), zodat een
    voorbeeld precies dezelfde invoer doorrekent als de opslag daarna bewaart.
    """
    structuur = productie = None
    if isinstance(data.get("structuur"), dict) and data["structuur"]:
        structuur, fout = structuur_invoer(data["structuur"], recipe)
        if fout is not None:
            return None, fout
    vd: dict[str, Any] = {}
    if isinstance(data.get("productie"), dict) and data["productie"]:
        ruw, fout = productie_invoer(data["productie"])
        if fout is not None:
            return None, fout
        vd = (ruw or {}).pop("_vd")
        productie = {k: v for k, v in (ruw or {}).items() if v is not None}
    return {
        "structuur": structuur,
        "productie": productie,
        "loaded_updated_at": (structuur or {}).pop("loaded_updated_at", None),
        "verlies_standaard": tuple(
            veld in vd and vd[veld] is None for veld in ("production_loss", "bake_loss")
        ),
    }, None


def structuur_invoer(
    data: dict[str, Any], recipe: Recipe
) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """De argumenten voor ``update_recipe_structure`` uit het verzoek van het scherm.

    Gedeeld door het opslaan en het voorbeeld (``recipe_rekenblad_view``), zodat een voorbeeld
    precies dezelfde invoer doorrekent als de opslag daarna bewaart.
    """
    from recipes.serializers import RecipeStructureUpdateSerializer

    serializer = RecipeStructureUpdateSerializer(data=data)
    if not serializer.is_valid():
        first_error = first_serializer_error(serializer.errors)
        return None, JsonResponse({"error": first_error}, status=400)

    vd = serializer.validated_data
    cat_id_raw = vd.get("category_id")
    cat_name_raw = vd.get("category", "")
    clear_category = ("category_id" in data and not cat_id_raw) or (
        "category" in data and not cat_name_raw
    )
    return {
        "name": vd["name"],
        "ingredient_inputs": (
            _parse_ingredients(vd["ingredients"]) if vd.get("ingredients") else None
        ),
        "component_inputs": _parse_components(vd["components"]) if vd.get("components") else None,
        "notes": _notities(vd, data, recipe),
        "input_mode": vd.get("input_mode", "gram"),
        "prep_time_hours": vd.get("prep_time_hours"),
        "category_id": int(cat_id_raw) if cat_id_raw else None,
        "category_name": cat_name_raw or None,
        "clear_category": clear_category,
        "modified_child_recipes": vd.get("modified_child_recipes"),
        "preparation_steps": vd.get("preparation_steps"),
        "loaded_updated_at": vd["loaded_updated_at"],
        "weiger_zonder_hoeveelheid": True,
    }, None


def productie_invoer(data: dict[str, Any]) -> tuple[dict[str, Any] | None, JsonResponse | None]:
    """De argumenten voor ``update_recipe_production`` (plus ``_vd``, de gevalideerde data)."""
    from recipes.serializers import RecipeProductionUpdateSerializer

    serializer = RecipeProductionUpdateSerializer(data=data)
    if not serializer.is_valid():
        first_error = first_serializer_error(serializer.errors)
        return None, JsonResponse({"error": first_error}, status=400)
    vd = serializer.validated_data
    return {
        "default_quantity": vd.get("default_quantity"),
        # Het batchgewicht (R16e): wat de bakker als gewicht typt; het stuk volgt eruit.
        "batch_g": vd.get("batch_g"),
        "production_loss": vd.get("production_loss"),
        "bake_loss": vd.get("bake_loss"),
        "houd_voorraad": vd.get("houd_voorraad"),
        "uitgang": vd.get("uitgang"),
        "voorraad_eenheid": vd.get("voorraad_eenheid"),
        "batch_invoer": vd.get("batch_invoer"),
        "_vd": vd,
    }, None


def opslagfout(exc: Exception, waar: str) -> JsonResponse:
    """Een fout uit de structuur-opslag als antwoord; onbekende fouten worden 500. Een terugval
    naar de oude invoer bestaat niet meer (plan oude invoer weg, O9): een getypte wijziging die
    niet kan, krijgt de melding van de server."""
    if isinstance(exc, ValidationError):
        return JsonResponse({"error": " ".join(exc.messages)}, status=400)
    if isinstance(exc, CircularReferenceError | RecipeNestingTooDeepError):
        return JsonResponse({"error": str(exc)}, status=400)
    if isinstance(exc, Recipe.DoesNotExist):
        return JsonResponse({"error": "Referenced recipe not found"}, status=400)
    if isinstance(exc, Ingredient.DoesNotExist):
        return JsonResponse({"error": _("Ingredient niet gevonden")}, status=400)
    if isinstance(exc, IntegrityError):
        # Harde rand onder het normalisatie-vangnet: letterlijke (parent, child)-dubbel.
        return JsonResponse({"error": _("Dit subrecept is al gekoppeld.")}, status=400)
    logger.exception(f"Unexpected error in {waar}")
    return JsonResponse({"error": _("Opslaan mislukt")}, status=500)
