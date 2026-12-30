"""GET /api/open-order/<token>/ en POST .../aanpassen/: terugkomst uit Mollie.

Zie ``docs/features/checkout-post.md`` (punt 5). Publiek op het tracking-token (uuid4,
staat ook in de bevestigingslink), met een rem per IP. Alleen binding en
foutvertaling; de logica zit in ``orders.services.open_order``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from django.urls import reverse
from django.utils.translation import gettext, gettext_noop
from django_ratelimit.decorators import ratelimit
from mollie.api.error import Error as MollieError
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_open_order import SHOP_URLS, OpenOrderStandSerializer
from api.views.webshop_order import _CsrfExemptSessionAuth
from core.logging import get_logger
from orders.services.open_order import laat_open_order_vervallen, open_order_stand

logger = get_logger(__name__)

# NL-bron; vertaald bij het antwoorden in de taal van de bezoeker (51T014).
NIET_GEVONDEN = gettext_noop("Deze bestelling is niet gevonden.")
NIET_GELUKT = gettext_noop("We konden je bestelling nu niet aanpassen. Probeer het zo nog eens.")


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def open_order_view(request: Any, token: UUID) -> Response:
    """Stand van de order: 200 met toestand en kaart-gegevens, 404 als hij niet van ons is."""
    stand = open_order_stand(str(token), request.tenant)
    if stand is None:
        return Response({"error": gettext(NIET_GEVONDEN)}, status=http_status.HTTP_404_NOT_FOUND)
    return Response(OpenOrderStandSerializer(stand).data)


@ratelimit(key="ip", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def open_order_aanpassen_view(request: Any, token: UUID) -> Response:
    """Laat de open order vervallen: 200 met de toestand erna; betaald = naar de bevestiging."""
    try:
        toestand = laat_open_order_vervallen(str(token), request.tenant, request=request)
    except (MollieError, ValueError):
        logger.warning("open_order_aanpassen_mislukt", exc_info=True)
        return Response(
            {"error": gettext(NIET_GELUKT)}, status=http_status.HTTP_503_SERVICE_UNAVAILABLE
        )
    if toestand is None:
        return Response({"error": gettext(NIET_GEVONDEN)}, status=http_status.HTTP_404_NOT_FOUND)
    bevestiging = reverse(
        "shop-confirmation", kwargs={"tracking_token": str(token)}, urlconf=SHOP_URLS
    )
    return Response({"toestand": toestand, "bevestiging_url": bevestiging})
