"""Het rekenblad van een recept (ADR-0027).

- ``GET /recipes/api/recipes/<id>/rekenblad/``: de opgeslagen vorm; met ``?versie=<id>`` die
  van een versie of proef, zoals het scherm hem opent.
- ``POST /recipes/api/recipes/<id>/rekenblad/voorbeeld/``: met de wijzigingen van het scherm,
  zonder op te slaan; met ``"versie": <id>`` op een open proef, precies als proef opslaan.
  Of met ``"wijzigingen"`` (R9b1): de getypte velden, in volgorde door ``pas_toe``
  (``recipes/services/recept_getypt.py``); niet samen met de oude invoer. Met ``"versie"`` en
  ``"wijzigingen"`` (R9c): de lijst op een open proef (``recipes/services/proef_getypt.py``).
- ``POST /recipes/api/recipes/rekenblad/voorbeeld/``: een nieuw recept, met de invoer van
  aanmaken, zonder iets aan te maken.

Het receptscherm stuurt alleen nog ``"wijzigingen"`` (plan oude invoer weg, O8/O9; slot in
``recipes/tests/test_scherm_rekent_niet.py``). ``"structuur"``/``"productie"`` en de invoer van
aanmaken blijven voor het harnas en de import.

Beide nemen de weergave-keuze van het scherm (klikproef 9 dec 2026): ``?keer=N`` op het
rekenblad, ``"weergave": {"keer": N}`` in het voorbeeld; het antwoord heeft dan ``"weergave"``:
N keer het recept (``recipes/services/rekenblad_weergave.py``).

Alleen HTTP: de logica staat in recipes/services/rekenblad.py en rekenblad_voorbeeld.py.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import (
    rekenblad_van_versie,
    voorbeeld,
    voorbeeld_nieuw,
    voorbeeld_proef,
    voorbeeld_uit_lijst,
)
from recipes.services.rekenblad_weergave import Weergave, met_weergave
from recipes.views.recipe_update_view import opslag_delen, opslagfout
from recipes.views.utils import first_serializer_error


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def recipe_rekenblad_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Het rekenblad van één recept van deze bakkerij."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        recipe = Recipe.objects.select_related("tenant").get(
            pk=recipe_id, tenant=tenant, is_active=True
        )
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    from recipes.serializers import VersieQuerySerializer

    query = VersieQuerySerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"error": "Not found"}, status=404)
    versie = None
    if query.validated_data.get("versie"):
        versie = _versie_van(recipe, query.validated_data["versie"])
        if versie is None:
            return JsonResponse({"error": "Not found"}, status=404)
    vraag, fout = _weergave_vraag({"keer": request.GET["keer"]} if "keer" in request.GET else None)
    if fout is not None:
        return fout
    try:
        with met_weergave(vraag):
            return JsonResponse(rekenblad_van_versie(versie) if versie else rekenblad(recipe))
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)


def _weergave_vraag(ruw: Any) -> tuple[Weergave | None, JsonResponse | None]:
    """De weergave-keuze van het scherm (klikproef 9 dec 2026), of None als er geen is gevraagd."""
    from recipes.serializers.weergave import WeergaveSerializer

    if ruw is None:
        return None, None
    if not isinstance(ruw, Mapping):
        return None, JsonResponse({"error": "Invalid weergave"}, status=400)
    serializer = WeergaveSerializer(data=ruw)
    if not serializer.is_valid():
        return None, JsonResponse({"error": "Invalid weergave"}, status=400)
    return serializer.weergave(), None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="120/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def recipe_rekenblad_voorbeeld_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """Het rekenblad met de wijzigingen van het scherm, zonder iets op te slaan.

    Body: ``{"structuur": <zoals structure-update>, "productie": <zoals production-update>}``;
    een deel dat ontbreekt of null is, is niet gewijzigd. Een fout geeft dezelfde melding als
    opslaan zou geven. Met receptversies aan mag er ook ``"producten"`` bij (zoals proef
    opslaan): de getypte getallen van een nieuwe proef die nog niet is opgeslagen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        recipe = Recipe.objects.select_related("tenant").get(
            pk=recipe_id, tenant=tenant, is_active=True
        )
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    # De weergave-keuze rekent alleen voor het scherm; elke weg hieronder geeft hem mee.
    vraag, fout = _weergave_vraag(data.pop("weergave", None))
    if fout is not None:
        return fout
    with met_weergave(vraag):
        return _voorbeeld_van(recipe, tenant, data)


def _voorbeeld_van(recipe: Recipe, tenant: Any, data: dict[str, Any]) -> JsonResponse:
    """Het voorbeeld voor *data*: getypt, proef, of de oude invoer."""
    if "wijzigingen" in data and data.get("versie") is not None:
        return _voorbeeld_proef_getypt(recipe, data)
    if "wijzigingen" in data:
        return _voorbeeld_getypt(recipe, tenant, data)
    if data.get("versie") is not None:
        return _voorbeeld_proef(recipe, data)

    invoer, fout = opslag_delen(data, recipe)
    if fout is not None:
        return fout
    assert invoer is not None
    producten, fout = _producten_invoer(recipe, data.get("producten"))
    if fout is not None:
        return fout
    try:
        return JsonResponse(
            voorbeeld(
                recipe,
                tenant,
                invoer["structuur"],
                invoer["productie"],
                producten=producten,
                verlies_standaard=invoer["verlies_standaard"],
            )
        )
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)
    except Exception as exc:  # noqa: BLE001 - zelfde vertaling als opslaan
        return opslagfout(exc, "recipe_rekenblad_voorbeeld_api")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="120/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def recipe_rekenblad_voorbeeld_nieuw_api(request: HttpRequest) -> JsonResponse:
    """Het rekenblad van een nieuw recept, zonder het aan te maken.

    Body: zoals ``create/``; sinds O4 ook ``{"wijzigingen", "kop"}`` (regel "leeg vel"). Een fout
    geeft dezelfde melding als aanmaken zou geven.
    """
    from recipes.serializers import RecipeCreateSerializer
    from recipes.views.recipe_create_view import lijst_body

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        if isinstance(data, dict) and "wijzigingen" in data:
            # Precies de weg van aanmaken (leeg recept + sla_getypt_op), teruggedraaid.
            vd, fout = lijst_body(data)
            if fout is not None:
                return fout
            return JsonResponse(voorbeeld_uit_lijst(tenant, vd["wijzigingen"], dict(vd["kop"])))
        serializer = RecipeCreateSerializer(data=data)
        if not serializer.is_valid():
            return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
        return JsonResponse(voorbeeld_nieuw(tenant, serializer.validated_data))
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)
    except Exception as exc:  # noqa: BLE001 - zelfde vertaling als aanmaken
        return opslagfout(exc, "recipe_rekenblad_voorbeeld_nieuw_api")


def _voorbeeld_proef_getypt(recipe: Recipe, data: dict[str, Any]) -> JsonResponse:
    """Het voorbeeld van een open proef met getypte wijzigingen (R9c), zoals proef opslaan. Sinds
    O5 ook op een oudere versie: die wordt bij opslaan een nieuwe proef met deze versie als basis
    (dezelfde snapshot), dus het voorbeeld is de lijst op de stand van die versie."""
    from recipes.serializers import ProefWijzigingenVoorbeeldSerializer
    from recipes.services.proef_getypt import voorbeeld_proef_getypt

    serializer = ProefWijzigingenVoorbeeldSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    vd = serializer.validated_data
    proef = _versie_van(recipe, vd["versie"])
    if proef is None or proef.status == RecipeVersionStatus.WEGGEGOOID:
        return JsonResponse({"error": "Not found"}, status=404)
    try:
        return JsonResponse(
            voorbeeld_proef_getypt(
                proef, vd["wijzigingen"], [dict(p) for p in vd.get("producten") or []]
            )
        )
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)
    except Exception as exc:  # noqa: BLE001 - zelfde vertaling als opslaan
        return opslagfout(exc, "recipe_rekenblad_voorbeeld_api")


def _voorbeeld_getypt(recipe: Recipe, tenant: Any, data: dict[str, Any]) -> JsonResponse:
    """Het voorbeeld met getypte wijzigingen (R9b1) op het live recept; met receptversies aan
    ook de getypte productgetallen van een nieuwe proef (R9d), zoals de oude invoer."""
    from recipes.serializers import WijzigingenVoorbeeldSerializer
    from recipes.services.recept_getypt import voorbeeld_getypt

    serializer = WijzigingenVoorbeeldSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    vd = serializer.validated_data
    producten = None
    versies = bool(getattr(recipe.tenant, "receptversies_aan", False))
    if versies:
        producten = [dict(p) for p in vd["producten"]] or None
    in_proef = versies and vd["nieuwe_proef"]
    try:
        return JsonResponse(
            voorbeeld_getypt(recipe, tenant, vd["wijzigingen"], producten, in_proef=in_proef)
        )
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)
    except Exception as exc:  # noqa: BLE001 - zelfde vertaling als opslaan
        return opslagfout(exc, "recipe_rekenblad_voorbeeld_api")


def _producten_invoer(
    recipe: Recipe, ruw: Any
) -> tuple[list[dict[str, Any]] | None, JsonResponse | None]:
    """De getypte getallen per product van een nieuwe proef, gelezen zoals proef opslaan ze leest.

    Alleen met receptversies aan: zonder versies gaan stuks en gewicht niet via het recept
    (``maakNaarProduct``) en rekent het voorbeeld er niet mee.
    """
    if not ruw or not getattr(recipe.tenant, "receptversies_aan", False):
        return None, None
    from recipes.serializers.recept_proef import ProefProductSerializer

    serializer = ProefProductSerializer(data=ruw, many=True)
    if not serializer.is_valid():
        fouten = serializer.errors
        # many=True: een lijst met per rij de fouten (een lege dict voor een goede rij).
        if isinstance(fouten, list):
            fouten = next((f for f in fouten if f), {})
        return None, JsonResponse({"error": first_serializer_error(fouten)}, status=400)
    return [dict(p) for p in serializer.validated_data], None


def _versie_van(recipe: Recipe, versie_id: int) -> RecipeVersion | None:
    """Een versie van dit recept, alleen als receptversies voor de bakkerij aan staan."""
    if not getattr(recipe.tenant, "receptversies_aan", False):
        return None
    return recipe.versions.filter(pk=versie_id).first()


def _voorbeeld_proef(recipe: Recipe, data: dict[str, Any]) -> JsonResponse:
    """Het voorbeeld van een open proef: de invoer zoals proef opslaan hem leest (ADR-0027)."""
    from recipes.serializers import ProefVoorbeeldSerializer
    from recipes.views.recept_proef_view import proef_structuur

    serializer = ProefVoorbeeldSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    vd = serializer.validated_data
    proef = _versie_van(recipe, vd["versie"])
    if proef is None or proef.status != RecipeVersionStatus.PROEF:
        return JsonResponse({"error": "Not found"}, status=404)
    structuur = proef_structuur(vd["structuur"], data.get("structuur") or {})
    try:
        return JsonResponse(
            voorbeeld_proef(
                proef,
                structuur,
                dict(vd.get("productie") or {}),
                [dict(p) for p in vd.get("producten") or []],
            )
        )
    except (ValueError, ArithmeticError):
        return JsonResponse({"error": _("Dit recept is niet door te rekenen.")}, status=400)
    except Exception as exc:  # noqa: BLE001 - zelfde vertaling als opslaan
        return opslagfout(exc, "recipe_rekenblad_voorbeeld_api")
