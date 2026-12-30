"""HTTP-voordeur voor de pakbon-intake (tenant-scoped).

De bakker uploadt een foto/scan van de pakbon; we maken een concept-``Levering`` met de
foto als bewijs en kicken de achtergrond-worker (``parse_pakbon``) die 'm leest. Tenant-
scoped op ``request.tenant`` met ``IsAuthenticated`` + bakker-rol - GEEN superuser/
platform_admin-pad (anders dan de recepten-import). ADR-0002: bind aan de serializer.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from sourcing.models import Inkoopfactuur, Supplier
from sourcing.serializers import (
    FactuurUploadSerializer,
    HandmatigeLeveringSerializer,
    PakbonUploadSerializer,
)
from sourcing.services.bon_aanbieden import bied_bon_aan, kick_worker
from sourcing.services.levering_handmatig import (
    HandmatigeLeveringError,
    HandmatigeRegel,
    bepaal_supplier,
    maak_handmatige_levering,
)
from sourcing.services.levering_prefill import (
    prefill_regels,
    recente_leveranciers,
    vorige_levering,
)


def kick_parse_factuur(factuur_id: int) -> None:
    """Start de parse_factuur-worker voor deze inkoopfactuur."""
    kick_worker("parse_factuur", factuur_id)


def _first_error(errors: Any) -> str:
    """Pak de eerste leesbare validatiefout (zonder recipes-view-utils te koppelen).

    Graaft door geneste fouten heen: een lijst-serializer (``regels``) levert een lijst
    van dicts op, en die mag de bakker niet als ``{'hoeveelheid': [...]}`` te zien krijgen.
    """
    ongeldig = _("Ongeldige invoer")
    if isinstance(errors, dict):
        for waarde in errors.values():
            gevonden = _first_error(waarde)
            if gevonden != ongeldig:
                return gevonden
        return ongeldig
    if isinstance(errors, list):
        for item in errors:
            gevonden = _first_error(item)
            if gevonden != ongeldig:
                return gevonden
        return ongeldig
    tekst = str(errors).strip()
    return tekst or ongeldig


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="20/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def pakbon_upload(request: HttpRequest) -> JsonResponse:
    """Upload een pakbon-foto; maak een concept-Levering + kick de lees-worker.

    POST /leveringen/api/upload/ (multipart, veld ``foto``).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    serializer = PakbonUploadSerializer(data={"foto": request.FILES.get("foto")})
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    levering = bied_bon_aan(
        tenant, serializer.validated_data["foto"], actor=request.user, request=request
    )
    return JsonResponse({"id": levering.pk, "status": levering.status}, status=201)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="20/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def levering_handmatig_aanmaken(request: HttpRequest) -> JsonResponse:
    """Leg een levering vast zonder pakbon (Graanbroeders, Landgoud).

    POST /leveringen/api/handmatig/ (JSON: leverancier, leveringsdatum, regels).
    De tenant komt uit ``request.tenant``, nooit uit de payload. ADR-0002: de view bindt
    aan de serializer en rekent zelf niets uit; de service is het fail-closed vangnet.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    serializer = HandmatigeLeveringSerializer(data=data)
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)
    payload = serializer.validated_data

    try:
        # Eén transactie om beide heen: een nieuw ingetikte leverancier mag niet
        # achterblijven als de levering zelf sneuvelt (dan stond hij voortaan wel in de
        # chips, zonder ooit iets geleverd te hebben).
        with transaction.atomic():
            supplier = bepaal_supplier(
                tenant,
                supplier_id=payload.get("supplier_id"),
                naam=payload.get("supplier_naam", ""),
            )
            levering = maak_handmatige_levering(
                tenant=tenant,
                supplier=supplier,
                leveringsdatum=payload["leveringsdatum"],
                regels=[HandmatigeRegel(**regel) for regel in payload["regels"]],
            )
    except HandmatigeLeveringError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="levering_handmatig_ingevoerd",
        target_type="levering",
        target_id=levering.pk,
        target_label=f"{supplier.name} {levering.leveringsdatum}",
        request=request,
    )
    return JsonResponse(
        {
            "id": levering.pk,
            "status": levering.status,
            "leverancier": supplier.name,
            "leveringsdatum": levering.leveringsdatum.isoformat(),
            "regels": levering.regels.count(),
        },
        status=201,
    )


def _decimal_tekst(waarde: Any) -> str | None:
    """Een decimaal als kort leesbaar getal ("4" i.p.v. "4.000"), of ``None``."""
    if waarde is None:
        return None
    genormaliseerd = waarde.normalize()
    return f"{genormaliseerd:f}"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def levering_handmatig_opties(request: HttpRequest) -> JsonResponse:
    """De keuzes voor het invoerscherm: leveranciers (laatst geleverde eerst) + vandaag.

    GET /leveringen/api/handmatig/opties/
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    leveranciers = [
        {
            "id": supplier.pk,
            "naam": supplier.name,
            "vorige_url": reverse("sourcing:levering_handmatig_vorige", args=[supplier.pk]),
        }
        for supplier in recente_leveranciers(tenant)
    ]
    return JsonResponse({"vandaag": timezone.localdate().isoformat(), "leveranciers": leveranciers})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def levering_handmatig_vorige(request: HttpRequest, supplier_id: int) -> JsonResponse:
    """Wat kwam er de vorige keer van deze leverancier: het voorstel voor "zelfde als toen".

    GET /leveringen/api/handmatig/vorige/<supplier_id>/ - leeg voorstel als er nog geen
    bevestigde levering is, geen fout: een eerste levering invoeren moet gewoon kunnen.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    supplier = Supplier.objects.filter(tenant=tenant, pk=supplier_id).first()
    if supplier is None:
        return JsonResponse({"error": _("Onbekende leverancier.")}, status=404)

    levering = vorige_levering(tenant, supplier)
    if levering is None:
        return JsonResponse({"leveringsdatum": None, "regels": []})

    return JsonResponse(
        {
            "leveringsdatum": levering.leveringsdatum.isoformat(),
            "regels": [
                {
                    "ingredient_id": regel.ingredient_id,
                    "naam": regel.naam,
                    "hoeveelheid": _decimal_tekst(regel.hoeveelheid),
                    "eenheid": regel.eenheid,
                    "inhoud_per_stuk": _decimal_tekst(regel.inhoud_per_stuk),
                    "inhoud_eenheid": regel.inhoud_eenheid,
                }
                for regel in prefill_regels(levering)
            ],
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def levering_invoeren_page(request: HttpRequest) -> HttpResponse:
    """Het invoerscherm zelf: leverancier, datum, regels. Data komt van de opties-feed."""
    return render(request, "sourcing/levering_invoeren.html")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="20/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def factuur_upload(request: HttpRequest) -> JsonResponse:
    """Upload een inkoopfactuur; maak een concept-factuur + kick de lees-worker.

    POST /leveringen/api/factuur/upload/ (multipart, veld ``bestand``). De worker leest
    de factuur, koppelt de regels aan de leveringen en zet niets door: de prijzen landen
    pas als de bakker op het afstemscherm akkoord geeft.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    serializer = FactuurUploadSerializer(data={"bestand": request.FILES.get("bestand")})
    if not serializer.is_valid():
        return JsonResponse({"error": _first_error(serializer.errors)}, status=400)

    factuur = Inkoopfactuur.objects.create(
        tenant=tenant, bestand=serializer.validated_data["bestand"]
    )
    kick_parse_factuur(factuur.pk)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="inkoopfactuur_geupload",
        target_type="inkoopfactuur",
        target_id=factuur.pk,
        target_label=f"Factuur {factuur.pk}",
        request=request,
    )
    return JsonResponse({"id": factuur.pk, "status": factuur.status}, status=201)
