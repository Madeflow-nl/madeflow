"""Openbare stand "Vandaag nog te koop in de bakkerij" (geen auth, ratelimit per IP).

Wordt gelezen door het venster op de bestelsite en, via de eigen site van de
bakkerij, op haar hoofddomein. Alleen HTTP: de inhoud en de regels over wat
zichtbaar is staan in ``production/services/vandaag_te_koop.py``.
"""

from __future__ import annotations

from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.models import Tenant
from production.services.vandaag_te_koop import CACHE_SECONDEN, vandaag_te_koop


def _allowed_origin(request: HttpRequest, tenant: Tenant) -> str:
    origin = request.headers.get("Origin", "")
    if not tenant.domain:
        return ""
    allowed = {f"https://{tenant.domain}", f"https://www.{tenant.domain}"}
    return origin if origin in allowed else ""


@require_GET
@ratelimit(key="ip", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def vandaag_te_koop_view(request: HttpRequest) -> JsonResponse:
    """Wat er vandaag nog vrij te koop is, of alleen ``{"zichtbaar": false}``."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    response = JsonResponse(vandaag_te_koop(tenant), json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = f"public, max-age={CACHE_SECONDEN}"
    origin = _allowed_origin(request, tenant)
    if origin:
        response["Access-Control-Allow-Origin"] = origin
        response["Vary"] = "Origin"
    return response
