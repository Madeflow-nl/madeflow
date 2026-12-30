"""Order payment-link webhook voor Mollie betaalverzoek-callbacks.

Apart, publiek endpoint: matcht op ``Order.mollie_payment_link_id`` en maakt de
order definitief bij betaling. Bewust NIET de factuur-webhook delen (die matcht
op ``Invoice.mollie_payment_link_id`` en zou een order-link niet vinden). Zelfde
plain-Django-patroon als ``views_invoice_webhook.py``.
"""

from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.logging import get_logger
from orders.models import Order
from payments.forms import MollieWebhookForm

logger = get_logger(__name__)


@csrf_exempt
@require_POST
def order_payment_webhook(request: HttpRequest) -> HttpResponse:
    """Handle Mollie payment-link webhook voor order-betaalverzoeken.

    Mollie stuurt een POST met de payment-link id. We verifieren server-side bij
    Mollie (``paidAt``) en maken de order definitief (``pending -> processing``).
    De betaald-logica leeft in de gedeelde service ``confirm_order_paid_from_mollie``;
    de webhook blijft puur HTTP-binding.

    Retourneert altijd 200 OK zodat Mollie niet blijft retryen.
    """
    webhook_form = MollieWebhookForm(request.POST)
    if not webhook_form.is_valid():
        logger.warning("order_webhook_no_id")
        return HttpResponse("OK", status=200)
    mollie_id = webhook_form.cleaned_data["id"]

    logger.info("order_webhook_received", extra={"mollie_id": mollie_id})

    try:
        with transaction.atomic():
            order = (
                # tenant-unscoped: webhook vindt tenant via opgeslagen provider-id; confirm-service verifieert status. D3-keyfallback blijft apart open.
                Order.objects.select_for_update()
                .select_related("tenant")
                .get(mollie_payment_link_id=mollie_id)
            )

            from orders.services.order_payment_confirm import confirm_order_paid_from_mollie

            result = confirm_order_paid_from_mollie(order)
            logger.info(
                "order_webhook_confirm_result",
                extra={"order_number": order.order_number, "result": result},
            )

    except Order.DoesNotExist:
        logger.warning("order_webhook_not_found", extra={"mollie_id": mollie_id})
        _vangnet_gearchiveerde_link(mollie_id)
    except Exception:
        logger.exception("order_webhook_error", extra={"mollie_id": mollie_id})

    return HttpResponse("OK", status=200)


def _vangnet_gearchiveerde_link(mollie_id: str) -> None:
    """Betaling op een link die na "betaalverzoek opnieuw" is ingetrokken: luid melden."""
    from orders.services.order_payment_link_opnieuw import meld_betaling_op_gearchiveerde_link

    try:
        meld_betaling_op_gearchiveerde_link(mollie_id)
    except Exception:
        logger.exception("order_webhook_vangnet_error", extra={"mollie_id": mollie_id})
