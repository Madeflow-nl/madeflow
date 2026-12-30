"""Invoice payment webhook for Mollie payment link callbacks."""

from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core.logging import get_logger
from orders.models import Invoice
from payments.forms import MollieWebhookForm

logger = get_logger(__name__)


@csrf_exempt
@require_POST
def invoice_payment_webhook(request: HttpRequest) -> HttpResponse:
    """Handle Mollie payment link webhook for invoice payments.

    Mollie sends a POST with the payment link ID. We verify with the
    Mollie API and update the invoice if paid. De betaald-logica zelf leeft in
    de gedeelde service ``confirm_invoice_paid_from_mollie`` (ook gebruikt door het
    herstel-commando); de webhook blijft puur HTTP-binding en is "gewoon informatie".

    Always returns 200 OK to prevent Mollie from retrying.
    """
    webhook_form = MollieWebhookForm(request.POST)
    if not webhook_form.is_valid():
        logger.warning("invoice_webhook_no_id")
        return HttpResponse("OK", status=200)
    mollie_id = webhook_form.cleaned_data["id"]

    logger.info(
        "invoice_webhook_received",
        extra={"mollie_id": mollie_id},
    )

    # Terugstorting van een creditfactuur op een betaallink-betaling: Mollie meldt
    # refund-overgangen op de webhook van de betaling. Die Payment hangt aan de
    # factuur zonder mandaat en hoort dus niet bij de incasso-afhandeling.
    from orders.services.credit_refund_sync import sync_credit_refunds_for_webhook

    if sync_credit_refunds_for_webhook(mollie_id, tenant=getattr(request, "tenant", None)):
        return HttpResponse("OK", status=200)

    # Automatische incasso: die betalingen hangen aan een Payment met een factuur
    # als doel, niet aan een Mollie-betaallink. Eerst dat pad proberen; vindt hij
    # niets, dan is het de gewone betaallink-webhook hieronder.
    from payments.services_direct_debit import process_invoice_direct_debit_webhook

    if (
        process_invoice_direct_debit_webhook(mollie_id, tenant=getattr(request, "tenant", None))
        is not None
    ):
        return HttpResponse("OK", status=200)

    try:
        with transaction.atomic():
            invoice = (
                # tenant-unscoped: webhook vindt tenant via opgeslagen provider-id; confirm-service verifieert status. D3-keyfallback blijft apart open.
                Invoice.objects.select_for_update()
                .select_related("tenant")
                .get(mollie_payment_link_id=mollie_id)
            )

            # Already paid — idempotent (vermijdt de Mollie-call; service is ook idempotent).
            if invoice.is_paid:
                logger.info(
                    "invoice_webhook_already_paid",
                    extra={"invoice_number": invoice.invoice_number},
                )
                return HttpResponse("OK", status=200)

            from orders.services.invoice_payment_confirm import confirm_invoice_paid_from_mollie

            result = confirm_invoice_paid_from_mollie(invoice)
            logger.info(
                "invoice_webhook_confirm_result",
                extra={"invoice_number": invoice.invoice_number, "result": result},
            )

    except Invoice.DoesNotExist:
        logger.warning(
            "invoice_webhook_not_found",
            extra={"mollie_id": mollie_id},
        )
    except Exception:
        logger.exception(
            "invoice_webhook_error",
            extra={"mollie_id": mollie_id},
        )

    return HttpResponse("OK", status=200)
