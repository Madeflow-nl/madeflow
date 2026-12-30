"""CSP violation report endpoint.

Browsers POSTen naar dit endpoint wanneer een Content-Security-Policy regel
overtreden wordt. De body is een JSON-payload met de overtreding. We loggen
die naar de Django logger zodat violations zichtbaar zijn in productie-logs.
"""

from __future__ import annotations

import json

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger

logger = get_logger(__name__)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def csp_report(request: HttpRequest) -> HttpResponse:
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return HttpResponse(status=204)

    # Een JSON-array/-string/-getal (of een niet-object onder "csp-report") is geen
    # rapport; zonder deze guard gaf .get() een 500 (POS-5).
    report = payload.get("csp-report", payload) if isinstance(payload, dict) else None
    if not isinstance(report, dict):
        return HttpResponse(status=204)
    logger.warning(
        "csp_violation",
        document_uri=report.get("document-uri", ""),
        violated_directive=report.get("violated-directive", ""),
        blocked_uri=report.get("blocked-uri", ""),
        source_file=report.get("source-file", ""),
        line_number=report.get("line-number", 0),
        host=request.get_host(),
    )
    return HttpResponse(status=204)
