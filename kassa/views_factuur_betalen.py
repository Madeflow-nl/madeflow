"""HTTP-laag van factuur betalen aan de kassa. Kern: services/factuur_betalen.py."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, cast

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from rest_framework.exceptions import ValidationError

from core.mixins import role_required
from core.models import TenantStaff
from kassa.serializers_factuur_betalen import FactuurBetalenSerializer, FactuurZoekSerializer
from kassa.services.device_trust import toestel_van
from kassa.services.factuur_betalen import (
    FactuurBetalenFout,
    betaal_factuur,
    zoek_open_facturen,
)
from orders.services.factuur_saldo import factuur_saldo

if TYPE_CHECKING:
    from django.http import HttpRequest


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def factuur_zoeken(request: HttpRequest) -> JsonResponse:
    """Open facturen die bij de zoekterm passen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    zoek = FactuurZoekSerializer(data=request.GET)
    if not zoek.is_valid():
        return JsonResponse({"detail": zoek.errors}, status=400)
    facturen = zoek_open_facturen(tenant, zoek.validated_data["q"])
    return JsonResponse(
        {
            "facturen": [
                {"id": f.id, "nummer": f.nummer, "naam": f.naam, "te_betalen": str(f.te_betalen)}
                for f in facturen
            ]
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def factuur_betalen(request: HttpRequest) -> JsonResponse:
    """Leg een betaling aan de kassa vast op een open factuur."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        payload = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"detail": gettext("Ongeldige JSON.")}, status=400)
    serializer = FactuurBetalenSerializer(data=payload)
    try:
        serializer.is_valid(raise_exception=True)
    except ValidationError as exc:
        return JsonResponse({"detail": exc.detail}, status=400)
    data: dict[str, Any] = dict(serializer.validated_data)
    try:
        invoice = betaal_factuur(
            tenant=tenant,
            invoice_id=data["invoice_id"],
            methode=data["methode"],
            bedrag=data.get("bedrag"),
            idempotency_key=str(data["idempotency_key"]),
            toestel=toestel_van(request),
            actor=cast("Any", request.user),
        )
    except FactuurBetalenFout as exc:
        return JsonResponse({"detail": str(exc)}, status=400)
    return JsonResponse(
        {
            "nummer": invoice.invoice_number,
            "voldaan": invoice.is_paid,
            "te_betalen": str(factuur_saldo(invoice).te_betalen),
        }
    )
