"""POST /api/orders/<token>/retour/: klant meldt een retour aan (docs/features/retour.md).

Publiek met het volgtoken in de URL als autorisatie, ratelimit per IP. Alleen binding
en foutvertaling; de regels en de code toetst ``orders.services.retour_aanmelden``.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_retour import RetourAanmeldenSerializer
from api.views.webshop_order import _CsrfExemptSessionAuth
from orders.services.retour_aanmelden import (
    OrderNietGevonden,
    RetourGeweigerd,
    meld_retour_aan,
    retour_statuslabel,
)
from orders.services.retour_betalen import betaal_retourlabel
from orders.services.retour_label import LabelbetalingGeweigerd


@ratelimit(key="ip", rate="5/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def retour_aanmelden_view(request: Any, tracking_token: str) -> Response:
    """201 met de nieuwe retour; 400 met een zin; 404 bij een onbekend token."""
    serializer = RetourAanmeldenSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    regels = [(regel["orderregel_id"], regel["aantal"]) for regel in data["regels"]]
    try:
        retour = meld_retour_aan(
            request.tenant, tracking_token, regels, data["reden"], data["code"]
        )
    except OrderNietGevonden:
        return Response(
            {"error": gettext("Deze bestelling bestaat niet.")},
            status=http_status.HTTP_404_NOT_FOUND,
        )
    except RetourGeweigerd as exc:
        return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
    return Response(
        {
            "status": retour.status,
            "status_label": retour_statuslabel(retour),
            "gratis": retour.gratis,
        },
        status=http_status.HTTP_201_CREATED,
    )


@ratelimit(key="ip", rate="5/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def retour_betalen_view(request: Any, tracking_token: str, retour_id: int) -> Response:
    """Betaallink voor het retourlabel; geen body, het bedrag rekent de server."""
    try:
        url = betaal_retourlabel(request.tenant, tracking_token, retour_id)
    except OrderNietGevonden:
        return Response(
            {"error": gettext("Deze retour bestaat niet.")}, status=http_status.HTTP_404_NOT_FOUND
        )
    except LabelbetalingGeweigerd as exc:
        return Response({"error": str(exc)}, status=http_status.HTTP_400_BAD_REQUEST)
    return Response({"betaal_url": url})
