"""Inkomende webhook van Exact Online (platformadres), luisterpost (COMMIT_16a).

* Geen geheim ingesteld (``EXACT_WEBHOOK_SECRET``)  -> 404: de route staat uit (fail-closed),
  dus Exact kan ook niet abonneren.
* Body groter dan 64 kB                           -> 413, vóór het parsen.
* Geen melding (aanmelding bij het abonneren)     -> 200.
* Handtekening fout of afwezig                    -> 401.
* Geldige melding                                 -> 200 en een logregel met soort, actie en
  administratie (nooit de inhoud). Verwerken volgt in COMMIT_16b, na spike-toets B.
"""

from __future__ import annotations

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from orders.services.providers import exact_webhooks

logger = get_logger(__name__)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="120/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def exact_webhook(request: HttpRequest) -> HttpResponse:
    """Ontvang een melding van Exact; alleen HTTP, de controle zit in de service."""
    secret = str(getattr(settings, "EXACT_WEBHOOK_SECRET", "") or "")
    if not secret:
        return HttpResponse(status=404)
    if len(request.body) > exact_webhooks.MAX_BODY_BYTES:
        logger.warning("exact_webhook_oversized", extra={"content_length": len(request.body)})
        return HttpResponse(status=413)
    body = request.body.decode("utf-8", errors="replace")
    content, hash_code = exact_webhooks.parse(body)
    if not content:
        logger.info("exact_webhook_registration")
        return HttpResponse(status=200)
    if not exact_webhooks.verify(body, hash_code, secret):
        logger.warning("exact_webhook_bad_signature")
        return HttpResponse(status=401)
    logger.info("exact_webhook_received", extra=exact_webhooks.summary(content))
    return HttpResponse(status=200)
