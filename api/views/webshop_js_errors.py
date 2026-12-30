"""Webshop JS-error beacon endpoint.

Logt JS-errors die in de browser van de klant optreden. Geen DB-opslag,
alleen Django-logs. Bedoeld om patronen te ontdekken (welke browsers,
welke pagina's, hoe vaak) zonder een full-blown frontend error tracker
op te tuigen.

Altijd ``204 No Content`` terug, ook bij ongeldige payload. De client
mag nooit zichtbaar falen op een crash-rapport. Ongeldige payloads
worden wel apart gelogd als ``js_error_invalid_payload`` zodat we het
kunnen zien.
"""

from __future__ import annotations

from typing import Any

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from api.serializers.webshop_js_errors import JsErrorSerializer
from core.logging import get_logger

logger = get_logger(__name__)


@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@api_view(["POST"])  # type: ignore[untyped-decorator]
@authentication_classes([])  # type: ignore[untyped-decorator]
@permission_classes([])  # type: ignore[untyped-decorator]
def js_error_log_view(request: Any) -> Response:
    """Accept and log a JS error beacon. Always returns 204."""
    serializer = JsErrorSerializer(data=request.data)
    if not serializer.is_valid():
        logger.warning("js_error_invalid_payload", errors=str(serializer.errors)[:500])
        return Response(status=http_status.HTTP_204_NO_CONTENT)

    data = serializer.validated_data
    tenant = getattr(request, "tenant", None)
    tenant_slug = getattr(tenant, "slug", None) if tenant else None

    logger.warning(
        "js_error",
        error_type=data.get("type", "error"),
        js_message=data["message"],
        source=data.get("source", ""),
        js_lineno=data.get("lineno", 0),
        js_colno=data.get("colno", 0),
        stack=data.get("stack", ""),
        page_url=data.get("url", ""),
        ua=data.get("ua", ""),
        tenant=tenant_slug,
    )
    return Response(status=http_status.HTTP_204_NO_CONTENT)
