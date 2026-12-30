"""BTCPay-webhook-ontvanger (PLAN_BITCOIN_BETAALMETHODE COMMIT_4).

Apart publiek endpoint naast de Mollie-webhooks (patroon
``views_order_webhook.py``): matcht op ``Payment.btcpay_invoice_id``. De
buitendeur is de HMAC-SHA256-handtekening over de RAW body (header
``BTCPay-Sig``), geverifieerd met het webhook-secret van de tenant die via de
Payment wordt geresolveerd; daarna wordt de invoice ALTIJD server-side
herverifieerd in ``process_btcpay_invoice`` (payload nooit vertrouwd).

Antwoordt op verwerkbare requests altijd 200: weigeren = stil 200 + niets
muteren + log, anders retryt BTCPay eindeloos. De payload gaat bewust niet
door een Form: het enige gelezen veld (``invoiceId``) is een lookup-key die
nooit vertrouwd wordt; HMAC + herverificatie zijn de echte poort (ADR-0002:
twee lagen zitten hier in handtekening + server-side fetch).
"""

from __future__ import annotations

import hashlib
import hmac
import json

from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from payments.models import Payment
from payments.payment_target import payment_tenant
from payments.services_btcpay import BtcpayError, process_btcpay_invoice

logger = get_logger(__name__)


def _valid_signature(raw_body: bytes, sig_header: str, secret: str) -> bool:
    """Timing-safe HMAC-SHA256-vergelijking over de raw body (``sha256=<hex>``)."""
    if not secret or not sig_header:
        return False
    digest = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={digest}", sig_header)


@csrf_exempt
@require_POST
@ratelimit(key="ip", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def btcpay_webhook(request: HttpRequest) -> HttpResponse:
    """Verwerk een BTCPay-webhook: HMAC-poort, dan fail-closed settle-pad.

    Volgorde is bewust: eerst de Payment (en daarmee de tenant) resolven via
    de invoice-id, DAN het secret van díé tenant checken. Zo kan een webhook
    voor tenant A nooit met het secret van tenant B worden afgetekend.
    """
    raw_body = request.body
    try:
        payload = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        logger.warning("btcpay_webhook_malformed_body")
        return HttpResponse("OK", status=200)

    invoice_id = str(payload.get("invoiceId", "") or "") if isinstance(payload, dict) else ""
    if not invoice_id:
        logger.warning("btcpay_webhook_no_invoice_id")
        return HttpResponse("OK", status=200)

    payment = (
        Payment.objects.select_related("order__tenant", "invoice__tenant")
        .filter(btcpay_invoice_id=invoice_id)
        .first()
    )
    if payment is None:
        logger.warning("btcpay_webhook_payment_not_found", invoice_id=invoice_id)
        return HttpResponse("OK", status=200)

    tenant = payment_tenant(payment)
    settings_obj = getattr(tenant, "payment_settings", None)
    secret = str(getattr(settings_obj, "btcpay_webhook_secret", "") or "")
    sig_header = request.headers.get("BTCPay-Sig", "")
    if not _valid_signature(raw_body, sig_header, secret):
        logger.warning("btcpay_webhook_bad_signature", invoice_id=invoice_id, tenant=tenant.pk)
        return HttpResponse("OK", status=200)

    try:
        process_btcpay_invoice(invoice_id)
    except Payment.DoesNotExist:
        # Race: Payment verdween tussen lookup en lock; stil 200, BTCPay retryt niet.
        logger.warning("btcpay_webhook_payment_gone", invoice_id=invoice_id)
    except BtcpayError:
        # Node onbereikbaar bij herverificatie: niets gemuteerd. 200 + log; de
        # reconciliatie-poll (COMMIT_6) haalt gemiste settles alsnog binnen.
        logger.warning("btcpay_webhook_verification_unavailable", invoice_id=invoice_id)
    except Exception:
        logger.exception("btcpay_webhook_error", invoice_id=invoice_id)

    return HttpResponse("OK", status=200)
