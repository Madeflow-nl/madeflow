"""Publiek endpoint dat het deeg van een mandje tien minuten vasthoudt.

Zelfde vorm en zelfde ritme als het tijdsblok-hold (``webshop_slots.py``): een
zachte reservering die vanzelf vervalt, geclaimd zodra de klant gaat afrekenen
en daarna elke paar minuten ververst. Falen blokkeert de checkout niet; de harde
muur is ``check_and_reserve`` bij het indienen.

De klant stuurt alleen wat hij wil kopen. Hoeveel deeg dat is rekent de server
uit, want een meegestuurd gewicht zou een klant zijn eigen verbruik laag laten
houden.
"""

from __future__ import annotations

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api.serializers.webshop_dough_hold import DoughHoldRequestSerializer
from products.services.dough_hold import hold_cart_dough, holder_id


class _CsrfExemptSessionAuth(SessionAuthentication):  # type: ignore[misc]
    """Session auth zonder CSRF-handhaving, zoals het order-endpoint.

    Zonder dit krijgt een INGELOGDE klant een 403 op deze POST en faalt de claim
    stil: de winkel leest de response niet, want de hold is zacht. De feature zou
    dan precies voor de groep die vaker bestelt niets doen.
    """

    def enforce_csrf(self, request: Request) -> None:
        return


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([_CsrfExemptSessionAuth])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def dough_hold_view(request: Request) -> Response:
    """Houd het deeg van dit mandje vast voor deze sessie, of ververs het."""
    serializer = DoughHoldRequestSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=http_status.HTTP_400_BAD_REQUEST)
    data = serializer.validated_data
    claims = hold_cart_dough(
        request.tenant,
        data["date"],
        holder_id(request.session),
        [(item["product_id"], item["quantity"]) for item in data["items"]],
        client_ip=get_client_ip(request),
    )
    # Het aantal potten terug, niet de grammen: de klant hoeft de bakkerij-
    # interne kilo's niet te kennen, en de webshop doet er niets mee.
    return Response({"ok": True, "pools": len(claims)})
