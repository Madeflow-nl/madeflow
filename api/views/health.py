"""Health-check endpoint voor uptime monitoring."""

from __future__ import annotations

from django_ratelimit.decorators import ratelimit
from rest_framework import status as http_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response


@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
def health(request: Request) -> Response:
    """Health check endpoint — verifies database connectivity."""
    from django.db import connection

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return Response(
            {"status": "error", "detail": "database unreachable"},
            status=http_status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    from bakery_backoffice import __version__

    return Response({"status": "ok", "version": __version__})
