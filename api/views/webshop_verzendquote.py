"""POST /api/verzendquote/: verzending van een mand (docs/features/verzenden-per-post.md).

Publiek en zonder side-effects: de mand en de checkout vragen hier wat verzenden
kost en waarom. ``create_order`` rekent bij het bestellen zelf opnieuw.
"""

from __future__ import annotations

from typing import Any

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_verzendquote import VerzendquoteSerializer
from api.views.webshop_dates import _resolve_account_and_category
from api.views.webshop_order import _CsrfExemptSessionAuth
from orders.services.verzendquote import verzendquote


def _bedrag(waarde: Any) -> str | None:
    return None if waarde is None else f"{waarde:.2f}"


@ratelimit(key="ip", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def verzendquote_view(request: Any) -> Response:
    """Soort, prijs, gratis en reden voor de meegestuurde mand; 400 bij een ongeldige mand."""
    serializer = VerzendquoteSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    tenant = request.tenant
    account, price_category = _resolve_account_and_category(request, tenant)
    regels = [(regel["product_id"], regel["quantity"]) for regel in data["lines"]]
    try:
        gratis = [
            (regel["product_id"], regel["quantity"]) for regel in data.get("gratis_lines", [])
        ]
        quote = verzendquote(
            tenant, regels, price_category, account, data["fulfilment_type"], gratis_regels=gratis
        )
    except ValueError as exc:
        return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
    verzending = quote.verzending
    return Response(
        {
            "soort": verzending.soort,
            "prijs": _bedrag(quote.prijs),
            "gratis": verzending.gratis,
            "reden": verzending.reden,
            "past_door_brievenbus": verzending.past_door_brievenbus,
            "nog_tot_gratis": _bedrag(quote.nog_tot_gratis),
            # Verzendkosten per pakket (docs/features/verzenden-per-post.md): "prijs" is het
            # totaal, dit is het aantal pakketten en de prijs van één pakket.
            "pakketten": verzending.pakketten,
            "prijs_per_pakket": _bedrag(quote.prijs_per_pakket),
        }
    )
