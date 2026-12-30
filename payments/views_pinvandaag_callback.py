"""De ingang waar Pin Vandaag zijn callback aflevert (PV_6a).

Pin Vandaag ondertekent de callback niet en stuurt hem één keer. Het bewijs is daarom het
geheim in het adres: elke betaling kreeg bij de start een eigen willekeurig geheim, en
alleen de hash staat op de betaling. De body wordt niet gelezen: het is alleen een trigger.
MadeFlow leest altijd zelf de status bij Pin Vandaag en laat die landen
(``PinVandaagTerminalProvider.refresh``).

Geen sessie en geen login. Komt een callback niet aan, dan haalt de opruimtaak de uitkomst op.
"""

from __future__ import annotations

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.core import _get_ip
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from payments.models import Payment
from payments.payment_target import payment_tenant
from payments.pinvandaag_wire import PinVandaagError
from payments.terminal_provider_pinvandaag import (
    PinVandaagTerminalProvider,
    callback_secret_hash,
)

logger = get_logger(__name__)

# Een geheim uit ``secrets.token_urlsafe(32)`` is 43 tekens; alles daarbuiten is geen geheim.
_MIN_SECRET, _MAX_SECRET = 32, 128


def _per_bakery_and_sender(group: str, request: HttpRequest) -> str:
    """Tel per bakkerij én afzender: Pin Vandaag levert alle bakkerijen af vanaf dezelfde adressen."""
    tenant = getattr(request, "tenant", None)
    return f"{getattr(tenant, 'pk', 0)}:{_get_ip(request)}"


def _ok() -> HttpResponse:
    return HttpResponse("OK", status=200)


def _not_found() -> HttpResponse:
    """Onbekend en verkeerd geheim geven hetzelfde antwoord: er lekt niets."""
    return HttpResponse("Niet gevonden", status=404)


@csrf_exempt
@require_POST
@ratelimit(key=_per_bakery_and_sender, rate="120/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def pinvandaag_callback(request: HttpRequest, secret: str) -> HttpResponse:
    """Verwerk een callback van Pin Vandaag; fail-closed op het geheim."""
    if not _MIN_SECRET <= len(secret) <= _MAX_SECRET:
        return _not_found()
    payment = (
        Payment.objects.filter(
            pos_provider=PinVandaagTerminalProvider.key,
            pos_callback_secret_hash=callback_secret_hash(secret),
        )
        .select_related("order")
        .first()
    )
    if payment is None:
        logger.warning("pinvandaag_callback_unknown_secret")
        return _not_found()

    tenant = payment_tenant(payment)
    request_tenant = getattr(request, "tenant", None)
    if request_tenant is not None and request_tenant.pk != tenant.pk:
        # Afgeleverd op de kassa van een andere bakkerij dan die van de betaling.
        logger.warning("pinvandaag_callback_wrong_host", payment_id=payment.pk)
        return _not_found()
    if not payment.pos_reference:
        # De start is nog niet vastgelegd; de statuscheck en de opruimtaak pakken hem op.
        logger.info("pinvandaag_callback_before_submission", payment_id=payment.pk)
        return _ok()
    try:
        PinVandaagTerminalProvider().refresh(tenant, payment)
    except ImproperlyConfigured:
        logger.warning("pinvandaag_callback_without_key", payment_id=payment.pk)
        return _ok()
    except PinVandaagError:
        # Pin Vandaag probeert niet opnieuw; de opruimtaak leest de status later zelf.
        logger.warning("pinvandaag_callback_status_unavailable", payment_id=payment.pk)
        return _ok()
    except Exception:
        logger.exception("pinvandaag_callback_error", payment_id=payment.pk)
        return _ok()
    logger.info("pinvandaag_callback_handled", payment_id=payment.pk)
    return _ok()
