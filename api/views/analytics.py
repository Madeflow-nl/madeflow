"""Analytics noop-endpoint voor product-view tracking.

Accepteert POST met product_id, date, timestamp. Data wordt nu niet
opgeslagen — endpoint bestaat voor toekomstige demand-forecasting.
Ratelimit toegevoegd in 3.2.3 omdat publieke POST altijd ratelimit
hoort te hebben (CLAUDE.md security-conventies).
"""

from __future__ import annotations

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.request import Request
from rest_framework.response import Response


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
def analytics_view_noop(request: Request) -> Response:
    """Noop endpoint for product view analytics. Returns 204.

    Accepts POST with product_id, date, timestamp.
    Data is not stored — endpoint exists for future demand forecasting.
    """
    return Response(status=http_status.HTTP_204_NO_CONTENT)
