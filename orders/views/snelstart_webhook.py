"""Inkomende SnelStart-webhook (cross-domain op madeflow.nl): de koppelsleutel.

Na "koppeling instellen" in SnelStart POST SnelStart
``{KoppelSleutel, ActionType: Create|Regenerate|Delete, ReferenceKey}`` (pagina "oAuth
Authenticatie" van het ontwikkelaarsportaal). De verwerking staat in
``orders/services/snelstart_coupling.py``; de ReferenceKey is het enige bewijs.

* Methode != POST -> 405
* Body > 1 MB     -> 413
* Anders          -> 200 + ``{"status": "received", "received_at": <iso>}``, ook bij een
  onbekende code: de afzender leert niets en SnelStart probeert niet opnieuw.

Logging: de uitkomst en de bakkerij, nooit de sleutel of de body.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger

logger = get_logger(__name__)

SNELSTART_LIFECYCLE_WEBHOOK_PATH = "/webhooks/snelstart/lifecycle/"

_MAX_BODY_BYTES = 1_048_576  # 1 MB
_BODY_PREFIX_BYTES = 200


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def snelstart_lifecycle_webhook(request: HttpRequest) -> JsonResponse:
    """Ontvang de koppelsleutel van SnelStart en verwerk hem."""
    body = request.body
    if len(body) > _MAX_BODY_BYTES:
        logger.warning(
            "snelstart_lifecycle_webhook_oversized",
            extra={"content_length": len(body)},
        )
        return JsonResponse({"status": "payload_too_large"}, status=413)

    from orders.services.snelstart_coupling import handle_webhook

    try:
        payload = json.loads(body.decode("utf-8") or "null")
    except (UnicodeDecodeError, json.JSONDecodeError):
        payload = None
    try:
        outcome = handle_webhook(payload)
        code, tenant_id = outcome.code, outcome.tenant_id
    except Exception:
        logger.exception("snelstart_webhook_failed")
        code, tenant_id = "error", None
    logger.info(
        "snelstart_webhook_handled",
        extra={"outcome": code, "tenant": tenant_id, "content_length": len(body)},
    )

    received_at = datetime.now(UTC).isoformat()
    return JsonResponse({"status": "received", "received_at": received_at}, status=200)
