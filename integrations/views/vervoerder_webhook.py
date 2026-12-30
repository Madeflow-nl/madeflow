"""Inkomende statusupdates van de vervoerder (cross-domain op madeflow.nl).

Dun zoals de Moneybird-webhook: token verifiëren, elke geldige hook als Celery-taak
in de wacht. De logica zit in ``integrations.services.zending_status``. Statusmatrix:
ongeldige JSON, geen dict, onbekend ``publiek_id`` of inactieve koppeling: 200 en
niets (pre-flight van de vervoerder moet slagen); fout token: 401.
"""

from __future__ import annotations

import json
import secrets
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from integrations.forms import VervoerderWebhookHookForm
from integrations.models import VervoerderKoppeling
from integrations.tasks import verwerk_vervoerder_webhook

logger = get_logger(__name__)


def _hooks(payload: dict[str, Any]) -> list[Any]:
    """De hooks uit een MyParcel-payload (``{"data": {"hooks": [...]}}``)."""
    data = payload.get("data")
    hooks = data.get("hooks") if isinstance(data, dict) else None
    return hooks if isinstance(hooks, list) else []


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def vervoerder_webhook(request: HttpRequest, publiek_id: Any, token: str) -> HttpResponse:
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, ValueError, TypeError):
        logger.warning("vervoerder_webhook_invalid_json")
        return HttpResponse(status=200)
    if not isinstance(payload, dict):
        return HttpResponse(status=200)
    koppeling = (
        # tenant-unscoped: tenant volgt uit publiek_id + token van de vervoerder-webhook
        VervoerderKoppeling.objects.filter(publiek_id=publiek_id).first()
    )
    if koppeling is None:
        logger.warning("vervoerder_webhook_unknown_koppeling")
        return HttpResponse(status=200)
    if not secrets.compare_digest(str(koppeling.webhook_token), str(token)):
        logger.warning("vervoerder_webhook_token_mismatch", extra={"koppeling_id": koppeling.pk})
        return HttpResponse(status=401)
    if not koppeling.is_active:
        return HttpResponse(status=200)
    for hook in _hooks(payload):
        form = VervoerderWebhookHookForm(hook if isinstance(hook, dict) else {})
        if not form.is_valid():
            continue  # geen statuswijziging (bijv. een labelhook) of rommel
        verwerk_vervoerder_webhook.delay(koppeling.tenant_id, koppeling.pk, dict(form.cleaned_data))
    return HttpResponse(status=200)
