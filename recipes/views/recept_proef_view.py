"""API voor receptversies en proeven (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B4).

Alleen HTTP: invoer via de proef-serializers, logica in ``recipes/services/recept_proef.py``.
Alles staat achter ``Tenant.receptversies_aan``; uit = 404.

    GET  /recipes/api/recipes/<id>/versies/                       versielijst
    GET  /recipes/api/recipes/<id>/versies/<versie_id>/           één versie met snapshot
    POST /recipes/api/recipes/<id>/proeven/                       nieuwe proef
    POST /recipes/api/recipes/<id>/proeven/<versie_id>/opslaan/   stand van een proef opslaan
                                                                  (het scherm: ``wijzigingen``;
                                                                  de oude invoer alleen nog voor
                                                                  harnas en import, O9)
    POST /recipes/api/recipes/<id>/proeven/<versie_id>/weggooien/ proef weggooien
    GET  /recipes/api/recipes/<id>/proeven/<versie_id>/gevolgen/  allergenen, declaratie, gewicht
    POST /recipes/api/recipes/<id>/proeven/<versie_id>/in-gebruik/ in gebruik nemen of plannen
"""

from __future__ import annotations

import json
import logging
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Ingredient, Recipe
from recipes.models_versie import RecipeVersion
from recipes.serializers import (
    InGebruikSerializer,
    ProefMakenSerializer,
    ProefOpslaanSerializer,
    ProefWijzigingenSerializer,
)
from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
from recipes.services.recept_proef import (
    ProefVerouderd,
    bewaar_proef,
    gooi_proef_weg,
    maak_proef,
    versies_overzicht,
)
from recipes.services.recept_subrecept import SubreceptKeuzeNodig, actieve_kindproeven
from recipes.services.recept_versie_grammen import grammen_van_versie
from recipes.services.recipe_create import CircularReferenceError, RecipeNestingTooDeepError
from recipes.views.recipe_crud_helpers import _parse_components, _parse_ingredients
from recipes.views.utils import first_serializer_error

logger = logging.getLogger(__name__)


def _recept(request: HttpRequest, recipe_id: int) -> Recipe | None:
    """Het recept van deze bakkerij, of None als het niet bestaat of versies uit staan."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not getattr(tenant, "receptversies_aan", False):
        return None
    return Recipe.objects.filter(pk=recipe_id, tenant=tenant, is_active=True).first()


def _versie(recipe: Recipe, versie_id: int) -> RecipeVersion | None:
    return recipe.versions.filter(pk=versie_id).first()


def _niet_gevonden() -> JsonResponse:
    return JsonResponse({"error": "Not found"}, status=404)


def _json(request: HttpRequest) -> dict[str, Any] | None:
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET"])
def versies_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """De versielijst van een recept (zonder snapshots)."""
    recipe = _recept(request, recipe_id)
    if recipe is None:
        return _niet_gevonden()
    return JsonResponse({"versies": versies_overzicht(recipe)})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET"])
def versie_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """Eén versie met snapshot en tussenstanden (voor de quickview en de vergelijkkolom)."""
    recipe = _recept(request, recipe_id)
    versie = _versie(recipe, versie_id) if recipe else None
    if versie is None:
        return _niet_gevonden()
    return JsonResponse(
        {
            "id": versie.pk,
            "nummer": versie.nummer,
            "status": versie.status,
            "naam": versie.naam,
            "snapshot": versie.snapshot,
            "wijzigingen": versie.wijzigingen,
            "tussenstanden": versie.tussenstanden,
            "bijgewerkt": versie.bijgewerkt.isoformat(),
            "kindproeven": [
                {
                    "id": k.pk,
                    "recept_id": k.recipe_id,
                    "naam": k.recipe.name,
                    "keuze": k.subrecept_keuze,
                    "snapshot": k.snapshot,
                    "wijzigingen": k.wijzigingen,
                }
                for k in actieve_kindproeven(versie)
            ],
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["GET"])
def versie_grammen_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """De grammen van een versie zoals het scherm hem opent (vergelijkkolom, B8c)."""
    recipe = _recept(request, recipe_id)
    versie = _versie(recipe, versie_id) if recipe else None
    if versie is None:
        return _niet_gevonden()
    try:
        meting = grammen_van_versie(versie)
    except ValidationError as exc:
        # Een oude versie die niet meer terug te zetten is (bijv. een verdwenen subrecept).
        return JsonResponse({"error": " ".join(exc.messages)}, status=409)
    return JsonResponse({"id": versie.pk, "nummer": versie.nummer, **meting})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def proef_maken_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Nieuwe proef op basis van de versie in gebruik of een gekozen versie."""
    recipe = _recept(request, recipe_id)
    if recipe is None:
        return _niet_gevonden()
    data = _json(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = ProefMakenSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    basis_id = serializer.validated_data.get("basis_id")
    basis = _versie(recipe, basis_id) if basis_id else None
    if basis_id and basis is None:
        return _niet_gevonden()
    try:
        proef = maak_proef(
            recipe,
            serializer.validated_data["naam"],
            basis=basis,
            actor=request.user,
            request=request,
        )
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    except Exception:
        logger.exception("Unexpected error in proef_maken_api")
        return JsonResponse({"error": _("Opslaan mislukt")}, status=500)
    return JsonResponse(
        {"id": proef.pk, "nummer": proef.nummer, "bijgewerkt": proef.bijgewerkt.isoformat()}
    )


def proef_structuur(s: dict[str, Any], ruw: dict[str, Any]) -> dict[str, Any]:
    """Gevalideerde structuurinvoer -> de vorm die de proefservice verwacht.

    Categorie leegmaken zoals de gewone structuur-opslag: het veld is meegestuurd maar leeg.
    """
    clear_category = ("category_id" in ruw and not s.get("category_id")) or (
        "category" in ruw and not s.get("category")
    )
    componenten = s.get("components") or []
    nieuw = any(c.get("new_recipe") for c in componenten)
    return {
        "category_name": s.get("category") or None,
        "clear_category": clear_category,
        "name": s["name"],
        "ingredient_inputs": _parse_ingredients(s["ingredients"]) if s.get("ingredients") else None,
        "component_inputs": None if nieuw or not componenten else _parse_components(componenten),
        # Het receptscherm stuurt geen notities mee: niet meegestuurd = laten staan.
        "notes": s.get("notes") if "notes" in ruw else None,
        "input_mode": s.get("input_mode", "gram"),
        "prep_time_hours": s.get("prep_time_hours"),
        "category_id": s.get("category_id"),
        "preparation_steps": s.get("preparation_steps"),
        "modified_child_recipes": s.get("modified_child_recipes"),
        "nieuw_subrecept": nieuw,
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="20/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def proef_opslaan_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """Sla een stand van de proef op (proefopslag; het live recept blijft onaangeroerd)."""
    recipe = _recept(request, recipe_id)
    proef = _versie(recipe, versie_id) if recipe else None
    if proef is None:
        return _niet_gevonden()
    data = _json(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    getypt = "wijzigingen" in data
    serializer = (ProefWijzigingenSerializer if getypt else ProefOpslaanSerializer)(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    vd = serializer.validated_data
    fout = _bewaar(
        proef,
        request,
        {} if getypt else proef_structuur(vd["structuur"], data.get("structuur") or {}),
        None if getypt else dict(vd.get("productie") or {}),
        producten=[dict(p) for p in vd.get("producten") or []],
        geladen_bijgewerkt=vd["geladen_bijgewerkt"],
        subrecept_keuzes=vd.get("subrecept_keuzes") or {},
        getypt=vd["wijzigingen"] if getypt else None,
        kop=dict(vd.get("kop") or {}) if getypt else None,
    )
    if fout is not None:
        return fout
    return JsonResponse(
        {
            "id": proef.pk,
            "wijzigingen": proef.wijzigingen,
            "bijgewerkt": proef.bijgewerkt.isoformat(),
        }
    )


def _bewaar(
    proef: RecipeVersion,
    request: HttpRequest,
    structuur: dict[str, Any],
    productie: dict[str, Any] | None,
    **invoer: Any,
) -> JsonResponse | None:
    """``bewaar_proef`` met de foutvertaling van de proefopslag; None = opgeslagen."""
    try:
        bewaar_proef(proef, structuur, productie, actor=request.user, request=request, **invoer)
    except SubreceptKeuzeNodig as e:
        return JsonResponse(
            {
                "error": " ".join(e.messages),
                "code": "subrecept_keuze",
                "subrecepten": e.subrecepten,
            },
            status=400,
        )
    except ProefVerouderd as e:
        return JsonResponse({"error": " ".join(e.messages), "code": "stale_write"}, status=409)
    except (CircularReferenceError, RecipeNestingTooDeepError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    except (Recipe.DoesNotExist, Ingredient.DoesNotExist):
        return JsonResponse({"error": _("Ingredient niet gevonden")}, status=400)
    except IntegrityError:
        return JsonResponse({"error": _("Dit subrecept is al gekoppeld.")}, status=400)
    except Exception:
        logger.exception("Unexpected error in proef_opslaan_api")
        return JsonResponse({"error": _("Opslaan mislukt")}, status=500)
    return None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def proef_weggooien_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """Zet een proef op weggegooid (niets wordt hard verwijderd)."""
    recipe = _recept(request, recipe_id)
    proef = _versie(recipe, versie_id) if recipe else None
    if proef is None:
        return _niet_gevonden()
    try:
        gooi_proef_weg(proef, actor=request.user, request=request)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    return JsonResponse({"id": proef.pk, "status": proef.status})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET"])
def proef_gevolgen_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """Wat verandert er als deze proef in gebruik gaat (voor de melding in het datumvenster)."""
    recipe = _recept(request, recipe_id)
    proef = _versie(recipe, versie_id) if recipe else None
    if proef is None:
        return _niet_gevonden()
    return JsonResponse(gevolgen_van(proef))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def proef_in_gebruik_api(request: HttpRequest, recipe_id: int, versie_id: int) -> JsonResponse:
    """Neem de proef in gebruik (direct) of plan hem voor een latere dag."""
    recipe = _recept(request, recipe_id)
    proef = _versie(recipe, versie_id) if recipe else None
    if proef is None:
        return _niet_gevonden()
    data = _json(request)
    if data is None:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = InGebruikSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    try:
        proef = neem_in_gebruik(
            proef,
            serializer.validated_data.get("ingangsdatum"),
            geladen_bijgewerkt=serializer.validated_data["geladen_bijgewerkt"],
            actor=request.user,
            request=request,
        )
    except ProefVerouderd as e:
        return JsonResponse({"error": " ".join(e.messages), "code": "stale_write"}, status=409)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    except Exception:
        logger.exception("Unexpected error in proef_in_gebruik_api")
        return JsonResponse({"error": _("Opslaan mislukt")}, status=500)
    return JsonResponse(
        {
            "id": proef.pk,
            "status": proef.status,
            "ingangsdatum": proef.ingangsdatum.isoformat() if proef.ingangsdatum else None,
        }
    )
