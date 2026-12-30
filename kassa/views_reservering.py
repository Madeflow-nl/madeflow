"""Kassamelding voor reserveer direct: ophalen (poll) en wegklikken. Alleen HTTP.

De logica staat in ``kassa/services/reserveringsmelding.py``; zie
``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

import json
from typing import Any, cast

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers_reservering import ReserveringGezienSerializer
from kassa.services.reserveringsmelding import (
    MeldingNietGevonden,
    kassa_meldingen,
    markeer_gezien,
)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def reservering_meldingen(request: HttpRequest) -> JsonResponse:
    """Ongeziene meldingen van vandaag; de kassa pollt dit elke 15 seconden."""
    tenant = request.tenant  # type: ignore[attr-defined]
    response = JsonResponse({"meldingen": kassa_meldingen(tenant)})
    response["Cache-Control"] = "no-store"
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def reservering_gezien(request: HttpRequest) -> JsonResponse:
    """Een medewerker tikt 'Gezien': de melding verdwijnt op elke kassa."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload: Any = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = ReserveringGezienSerializer(data=payload if isinstance(payload, dict) else {})
    if not serializer.is_valid():
        return JsonResponse({"detail": serializer.errors}, status=400)
    try:
        reservering = markeer_gezien(
            tenant, serializer.validated_data["reservering_id"], cast("Any", request.user)
        )
    except MeldingNietGevonden:
        return JsonResponse({"detail": gettext("Melding niet gevonden.")}, status=404)
    return JsonResponse({"reservering_id": reservering.pk, "gezien": True})
