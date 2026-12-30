"""GET /api/postcode/?postcode=&huisnummer=: straat en plaats voor het adresformulier.

Zie ``docs/features/checkout-post.md`` (punt 6). Publiek met een rem per IP; de logica
(PDOK, cache, fail-open) zit in ``orders.services.postcode_opzoeken``.
"""

from __future__ import annotations

from typing import Any

from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from api.serializers.webshop_postcode import PostcodeQuerySerializer
from orders.services.postcode_opzoeken import zoek_adres


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def postcode_view(request: Any) -> Response:
    """200 met ``gevonden`` en straat/plaats (leeg als niet gevonden); 400 bij een onzin-postcode."""
    serializer = PostcodeQuerySerializer(data=request.query_params)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    adres = zoek_adres(data["postcode"], data["huisnummer"])
    if adres is None:
        return Response({"gevonden": False, "straat": "", "plaats": ""})
    return Response({"gevonden": True, "straat": adres.straat, "plaats": adres.plaats})
