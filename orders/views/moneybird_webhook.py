"""Inkomend Moneybird paid-webhook-endpoint (cross-domain op madeflow.nl).

Moneybird POST't hier de ``sales_invoice_state_changed_to_paid`` event. Wij
verifieren het token, dedupliceren via de DB-laag (factuur al betaald) en
zetten een Celery-taak in de wacht die de factuur in MadeFlow op betaald zet.

De view is bewust dun: business logic woont in ``orders/tasks.py``.
"""

from __future__ import annotations

import json
import secrets

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from orders.forms import MoneybirdWebhookForm
from orders.models import AccountingConfig
from orders.services.accounting_oauth import MONEYBIRD_PAID_WEBHOOK_EVENT
from orders.tasks import process_moneybird_paid_webhook

logger = get_logger(__name__)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def moneybird_invoice_webhook(request: HttpRequest) -> HttpResponse:
    """Ontvang Moneybirds paid-webhook.

    Status-matrix:
      * Geen/ongeldige JSON of Form-invalid -> 200 + log + no-op (Moneybird doet bij
        webhook-registratie een pre-flight POST naar de URL en weigert te registreren
        als die geen 200 teruggeeft - "URL responds with HTTP code X, expected 200").
        Veilig: zonder geldig token + admin wordt er nooit een factuur op betaald gezet.
      * Onbekende ``administration_id`` -> 200 + log + no-op (geen Moneybird-retry forceren)
      * Token-mismatch -> 401 (fail-closed, verdacht)
      * Action != ``sales_invoice_state_changed_to_paid`` -> 200 + no-op
      * Happy -> 200 + taak in wacht
    """
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, ValueError, TypeError):
        logger.warning("moneybird_webhook_invalid_json")
        return HttpResponse(status=200)
    if not isinstance(payload, dict):
        logger.warning("moneybird_webhook_payload_not_dict")
        return HttpResponse(status=200)

    form = MoneybirdWebhookForm(payload)
    if not form.is_valid():
        # Pre-flight POST van Moneybird komt hier doorgaans terecht (ze sturen geen
        # echte payload-velden). Log + 200, anders weigert de registratie.
        logger.warning(
            "moneybird_webhook_form_invalid",
            extra={"errors": dict(form.errors), "payload_keys": list(payload.keys())},
        )
        return HttpResponse(status=200)
    cd = form.cleaned_data

    # Alleen ons geregistreerde event verwerken; andere events kunnen we wel
    # 200'en zodat Moneybird niet retryt, maar we doen er niks mee.
    if cd["action"] != MONEYBIRD_PAID_WEBHOOK_EVENT:
        return HttpResponse(status=200)

    # Tenant-lookup via administration_id (JSONField). webhook_token is een
    # EncryptedCharField met varierende ciphertext -> niet direct queryable.
    config = (
        # tenant-unscoped: query bepaalt tenant uit webhook administration_id
        AccountingConfig.objects.filter(
            provider="moneybird",
            is_active=True,
            credentials__administration_id=cd["administration_id"],
        )
        .select_related("tenant")
        .first()
    )
    if config is None:
        # Onbekende administratie (waarschijnlijk losgekoppeld in MadeFlow): 200
        # zodat Moneybird stopt met retryen. We zetten geen state om.
        logger.warning(
            "moneybird_webhook_unknown_administration",
            extra={"administration_id": cd["administration_id"]},
        )
        return HttpResponse(status=200)

    # Token-verificatie constant-time.
    if not secrets.compare_digest(config.webhook_token or "", cd["webhook_token"]):
        # Fail-closed: token-mismatch op een bekende administratie is verdacht.
        logger.warning(
            "moneybird_webhook_invalid_token",
            extra={"administration_id": cd["administration_id"]},
        )
        return HttpResponse(status=401)

    # Idempotentie zit in de Celery-taak (select_for_update + is_paid-check);
    # Moneybird heeft geen per-push delivery-id om hier op te de-dupen.
    process_moneybird_paid_webhook.delay(config.tenant_id, cd["entity_id"])
    return HttpResponse(status=200)
