"""Kassa-views: "Factuur sturen" vanuit Geschiedenis.

Cashier-gated, input via ``FactuurSturenSerializer`` (ADR-0002); de regels staan
fail-closed in ``kassa.services.factuur``.
"""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers_factuur import FactuurSturenSerializer
from kassa.services.factuur import factuur_gegevens, stuur_factuur


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def factuur_info(request: HttpRequest, order_id: int) -> JsonResponse:
    """Voorinvulling van de sheet, of de bestaande factuur."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        return JsonResponse(factuur_gegevens(tenant=tenant, order_id=order_id))
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def factuur_sturen(request: HttpRequest) -> JsonResponse:
    """Maak de factuur (zo nodig) en mail hem."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)

    serializer = FactuurSturenSerializer(data=payload, context={"request": request})
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data = serializer.validated_data

    try:
        resultaat = stuur_factuur(
            tenant=tenant,
            order_id=data["order_id"],
            email=data.get("email", ""),
            naam=data.get("naam", ""),
            adres=data.get("adres", ""),
            postcode=data.get("postcode", ""),
            plaats=data.get("plaats", ""),
            actor=request.user if request.user.is_authenticated else None,
        )
    except ValueError as exc:
        return JsonResponse({"detail": str(exc)}, status=400)

    invoice = resultaat.invoice
    return JsonResponse(
        {
            "invoice_number": invoice.invoice_number,
            "email": (invoice.recipient_snapshot or {}).get("email", ""),
            "is_paid": invoice.is_paid,
            "verstuurd": resultaat.verstuurd,
            "nieuw": resultaat.nieuw,
        }
    )
