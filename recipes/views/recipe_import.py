"""Superuser-voordeur voor de recepten-import: upload + status-poll.

De upload maakt een `RecipeImport` en kickt het parsen in een **los proces**
(detached `manage.py`-commando, bewust geen thread). De poll leest de status uit
de DB. Cross-tenant: een superuser kiest de doel-tenant. De zware logica leeft in
de serializer (validatie) en het commando (ingest/parse/match); de view is dun.

De schermen gebruiken de beheerlayout van de private app platform_admin als die
geïnstalleerd is, anders de neutrale ``beheer/base.html``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from django.apps import apps
from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from core.models import Tenant
from core.services.activity_log import log_activity
from core.views_styleguide import superuser_required
from recipes.models_import import RecipeImport, RecipeImportStatus
from recipes.serializers.recipe_import import (
    ConfirmConventionSerializer,
    ConfirmImportSerializer,
    RecipeImportLinkProductSerializer,
    RecipeImportUploadSerializer,
    ReviewEditSerializer,
)
from recipes.services.recipe_import.confirm import ConfirmError, confirm_import
from recipes.services.recipe_import.convention_match import confirm_convention
from recipes.services.recipe_import.convention_profile import ConventionError
from recipes.services.recipe_import.product_link import ProductLinkError, link_recipe_to_products
from recipes.services.recipe_import.review import ReviewEditError, apply_edit, build_review
from recipes.views.utils import first_serializer_error


def _beheer_base() -> str:
    """Basislayout: met platform_admin de beheerconsole, anders de neutrale schil."""
    if apps.is_installed("platform_admin"):
        return "platform_admin/base.html"
    return "beheer/base.html"


def _load_import(import_id: int) -> RecipeImport | None:
    # tenant-unscoped: superuser cross-tenant import-tool.
    return RecipeImport.objects.filter(pk=import_id).first()


@superuser_required
@require_http_methods(["GET"])
def recipe_import_start(request: HttpRequest) -> HttpResponse:
    """Voordeur: kies een doel-tenant + upload een bronbestand.

    Het formulier post (via JS) naar `recipe_import_upload` en stuurt daarna door
    naar het controlescherm. Cross-tenant: de superuser kiest in welke bakker de
    recepten landen.
    """
    # tenant-unscoped: superuser kiest cross-tenant de doel-tenant.
    tenants = Tenant.objects.all().order_by("name")
    # Recente imports tonen zodat je een controlescherm terugvindt nadat je weggeklikt bent
    # (de import blijft als RecipeImport-record bestaan; zonder lijst raak je 'm visueel kwijt).
    # tenant-unscoped: superuser cross-tenant import-tool.
    recent_imports = RecipeImport.objects.select_related("tenant").order_by("-created_at")[:10]
    return render(
        request,
        "recipes/import/start.html",
        {
            "active_page": "recipe_import",
            "beheer_base": _beheer_base(),
            "tenants": tenants,
            "recent_imports": recent_imports,
        },
    )


def kick_parse(import_id: int) -> None:
    """Start het parse-commando in een los proces (detached, geen thread, geen timeout)."""
    subprocess.Popen(  # noqa: S603 - vaste argv, geen shell, geen user-input in het pad
        [
            sys.executable,
            str(Path(settings.BASE_DIR) / "manage.py"),
            "parse_recipe_import",
            str(import_id),
        ],
        cwd=str(settings.BASE_DIR),
    )


@superuser_required
@require_http_methods(["POST"])
def recipe_import_upload(request: HttpRequest) -> JsonResponse:
    """Upload een bronbestand voor een doel-tenant; maak RecipeImport + kick parse."""
    payload: dict[str, Any] = {**request.POST.dict()}
    payload["source_file"] = request.FILES.get("source_file")
    serializer = RecipeImportUploadSerializer(data=payload)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)

    recipe_import = serializer.save(created_by=request.user)
    recipe_import.status = RecipeImportStatus.PARSING
    recipe_import.save(update_fields=["status"])
    kick_parse(recipe_import.pk)
    log_activity(
        tenant=recipe_import.tenant,
        actor=request.user,
        action="recipe_import_uploaded",
        target_type="recipe_import",
        target_id=recipe_import.pk,
        target_label=recipe_import.source_filename,
        request=request,
    )
    return JsonResponse({"import_id": recipe_import.pk, "status": recipe_import.status}, status=201)


@superuser_required
@require_http_methods(["GET"])
def recipe_import_poll(request: HttpRequest, import_id: int) -> JsonResponse:
    """Lees de status van een import uit de DB (geen herberekening)."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    return JsonResponse(
        {
            "import_id": recipe_import.pk,
            "status": recipe_import.status,
            "error_message": recipe_import.error_message,
        }
    )


@superuser_required
@require_http_methods(["GET"])
def recipe_import_page(request: HttpRequest, import_id: int) -> HttpResponse:
    """Het controlescherm (Alpine-app die met de review/poll/confirm-API praat)."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return redirect("recipes:recipe_import_start")
    return render(
        request,
        "recipes/import/review.html",
        {
            "active_page": "recipe_import",
            "beheer_base": _beheer_base(),
            "import_id": import_id,
            "tenant_name": recipe_import.tenant.name,
        },
    )


@superuser_required
@require_http_methods(["GET"])
def recipe_import_review(request: HttpRequest, import_id: int) -> JsonResponse:
    """Geef het geparste resultaat terug voor het controlescherm (recepten + vlaggen)."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    return JsonResponse(build_review(recipe_import))


@superuser_required
@require_http_methods(["PATCH"])
def recipe_import_edit(request: HttpRequest, import_id: int) -> JsonResponse:
    """Pas een bewerking toe op het geparste resultaat (veld/vlag/conflict)."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = ReviewEditSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    try:
        apply_edit(recipe_import, serializer.validated_data)
    except ReviewEditError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(build_review(recipe_import))


@superuser_required
@require_http_methods(["POST"])
def recipe_import_confirm(request: HttpRequest, import_id: int) -> JsonResponse:
    """Maak de gecontroleerde recepten echt aan in de doel-tenant."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = ConfirmImportSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    try:
        result = confirm_import(
            recipe_import,
            actor=request.user,
            recipe_indices=serializer.validated_data.get("recipe_indices"),
        )
    except ConfirmError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(
        {
            "created": result.created,
            "created_main": result.created_main,
            "all_done": result.all_done,
            "blocked": result.blocked,
            "status": recipe_import.status,
            # Kandidaten voor de product-koppel-picker op het klaar-scherm (tenant-gescopt).
            "products": _product_candidates(recipe_import.tenant),
        }
    )


def _product_candidates(tenant: Tenant) -> list[dict[str, Any]]:
    """Actieve producten van de tenant (id + naam) voor de product-koppel-picker."""
    from products.models import Product

    return list(
        Product.objects.for_tenant(tenant)
        .filter(is_active=True)
        .order_by("name")
        .values("id", "name")
    )


@superuser_required
@require_http_methods(["POST"])
def recipe_import_link_product(request: HttpRequest, import_id: int) -> JsonResponse:
    """Koppel een aangemaakt hoofdrecept aan bestaande producten + sync de allergenen erin."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    serializer = RecipeImportLinkProductSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    try:
        result = link_recipe_to_products(
            recipe_import.tenant,
            serializer.validated_data["recipe_id"],
            serializer.validated_data["product_ids"],
            sync_content=serializer.validated_data.get("sync_content", True),
            actor=request.user,
        )
    except ProductLinkError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse(result)


@superuser_required
@require_http_methods(["POST"])
def recipe_import_confirm_convention(request: HttpRequest, import_id: int) -> JsonResponse:
    """Bevestig de conventie van deze bakker: tenant-profiel + geanonimiseerde bibliotheek."""
    recipe_import = _load_import(import_id)
    if recipe_import is None:
        return JsonResponse({"error": "Import niet gevonden."}, status=404)
    try:
        data = json.loads(request.body) if request.body else {}
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = ConfirmConventionSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": first_serializer_error(serializer.errors)}, status=400)
    validated = serializer.validated_data
    try:
        confirm_convention(
            recipe_import,
            summary=validated["summary"],
            data={
                "flour_basis": validated.get("flour_basis", ""),
                "recipe_type": validated.get("recipe_type", ""),
            },
            actor=request.user,
        )
    except ConventionError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"status": "ok"})
