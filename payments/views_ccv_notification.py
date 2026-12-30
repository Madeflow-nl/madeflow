"""De ingang waar CCV zijn notificaties aflevert (CCV_4f).

Alleen HTTP: inhoud ontleden, de betaling en haar bakkerij vinden, de handtekening
controleren met de sleutel van die bakkerij, en dan pas de service. Er wordt nooit
gehandeld op een notificatie zonder geldige handtekening, en nooit op wat de inhoud over
de status beweert (``payments/ccv_notifications.py``).

Geen sessie en geen login: het bewijs is de handtekening. De statuscheck van de kassa
blijft het vangnet als een notificatie niet aankomt.
"""

from __future__ import annotations

import json

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.core import _get_ip
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from payments.ccv_client import client_for_tenant
from payments.ccv_notifications import (
    find_notification_payment,
    handle_notification,
    verify_notification,
)
from payments.ccv_wire import CcvError
from payments.payment_target import payment_tenant

logger = get_logger(__name__)


def _ignored() -> HttpResponse:
    """Hetzelfde antwoord voor elke notificatie die niets verandert: er lekt niets."""
    return HttpResponse("OK", status=200)


def _per_bakery_and_sender(group: str, request: HttpRequest) -> str:
    """Tel per bakkerij én afzender, niet per afzender alleen.

    CCV levert de notificaties van alle bakkerijen af vanaf dezelfde adressen. Met alleen
    het IP als sleutel delen alle bakkerijen één grens en kan een drukke zaak de
    notificaties van een andere laten weigeren (koude blik 22 nov 2026, bevinding 5).
    """
    tenant = getattr(request, "tenant", None)
    return f"{getattr(tenant, 'pk', 0)}:{_get_ip(request)}"


@csrf_exempt
@require_POST
@ratelimit(key=_per_bakery_and_sender, rate="120/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def ccv_notification(request: HttpRequest) -> HttpResponse:
    """Verwerk een notificatie van CCV; fail-closed op de handtekening.

    Antwoordt 200 voor alles wat verwerkt of genegeerd is, zodat CCV niet blijft herhalen.
    Alleen als CCV zelf niet te lezen was volgt 503: dan is er niets veranderd en mag CCV
    het opnieuw proberen.
    """
    raw_body = request.body
    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("ccv_notification_malformed_body")
        return _ignored()
    if not isinstance(payload, dict):
        logger.warning("ccv_notification_malformed_body")
        return _ignored()

    payment = find_notification_payment(payload.get("id"))
    if payment is None:
        logger.warning("ccv_notification_payment_not_found")
        return _ignored()

    tenant = payment_tenant(payment)
    request_tenant = getattr(request, "tenant", None)
    if request_tenant is not None and request_tenant.pk != tenant.pk:
        # Afgeleverd op de kassa van een andere bakkerij dan die van de betaling.
        logger.warning("ccv_notification_wrong_host", payment_id=payment.pk, tenant=tenant.pk)
        return _ignored()
    try:
        client = client_for_tenant(tenant)
    except ImproperlyConfigured:
        logger.warning("ccv_notification_without_key", payment_id=payment.pk, tenant=tenant.pk)
        return _ignored()
    if not verify_notification(raw_body, request.headers, client=client):
        logger.warning("ccv_notification_bad_signature", payment_id=payment.pk, tenant=tenant.pk)
        return _ignored()

    try:
        outcome = handle_notification(payment, payload)
    except CcvError:
        logger.warning("ccv_notification_verification_unavailable", payment_id=payment.pk)
        return HttpResponse("Later opnieuw", status=503)
    except Exception:
        logger.exception("ccv_notification_error", payment_id=payment.pk)
        return _ignored()
    logger.info("ccv_notification_handled", payment_id=payment.pk, outcome=outcome)
    return _ignored()
