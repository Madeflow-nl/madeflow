"""Idempotente providercreatie voor automatische incasso."""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.db import models, transaction
from mollie.api.error import ResponseError

from core.logging import get_logger
from core.services.host_urls import host_url
from payments.models import Payment
from payments.payment_intent import (
    TERMINAL_FAILURE_STATUSES,
    PaymentIntentAlreadyFailed,
    PaymentIntentConflict,
    mark_payment_intent_ambiguous,
    mark_payment_intent_rejected,
    mark_payment_intent_submitted,
    reserve_payment_intent,
)

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

DIRECT_DEBIT_METHOD = "directdebit"

# Bovengrens op het pogingnummer per ronde: een vangnet tegen een onmogelijke lus,
# geen functionele limiet (een factuur haalt in de praktijk nooit tien pogingen).
_MAX_ATTEMPT_PROBES = 100


def submit_direct_debit_intent(
    invoice: Any,
    tenant: Tenant,
    customer: Any,
    mandate: Any,
    amount: Decimal,
    service: Any,
) -> str:
    """Reserveer of adopteer de poging en stuur dezelfde sleutel naar Mollie.

    Waarheids-contract voor het pogingnummer (BTR-2026-0008): elke eerdere poging die
    de provider definitief afwees (``rejected``) óf die Mollie daarna als mislukt
    terugmeldde (``status`` in ``TERMINAL_FAILURE_STATUSES``) telt als verbruikt, zodat
    de volgende ronde een nieuwe sleutel en een nieuwe create krijgt. Een ``submitted``
    poging zonder uitkomst blijft ``pending_exists``. Een mandaatfout trekt het mandaat
    in en komt hier niet meer (``valid_mandate_for``).
    """
    payment = None
    try:
        verbruikt = Payment.objects.filter(
            invoice=invoice,
            intent_tenant_id=tenant.pk,
            method=DIRECT_DEBIT_METHOD,
        ).filter(
            models.Q(provider_creation_status=Payment.PROVIDER_CREATION_REJECTED)
            | models.Q(status__in=TERMINAL_FAILURE_STATUSES)
        )
        attempt = verbruikt.count() + 1
        for _ in range(_MAX_ATTEMPT_PROBES):
            key = f"incasso:factuur:{invoice.pk}:poging:{attempt}"
            try:
                reservation = reserve_payment_intent(
                    tenant=tenant,
                    invoice=invoice,
                    amount=amount,
                    method=DIRECT_DEBIT_METHOD,
                    idempotency_key=key,
                )
            except PaymentIntentAlreadyFailed:
                # Race met een webhook of een parallelle ronde: deze sleutel is intussen
                # verbruikt, de volgende is de nieuwe poging.
                attempt += 1
                continue
            payment = reservation.payment
            break
        else:
            raise PaymentIntentConflict("Geen vrij pogingnummer gevonden voor deze factuur.")
        intent_key = payment.idempotency_key
        if not intent_key:
            raise PaymentIntentConflict("De incassointentie heeft geen providersleutel.")
        if payment.direct_debit_mandate_id not in (None, mandate.pk):
            raise PaymentIntentConflict("De incassointentie hoort bij een andere machtiging.")
        if payment.direct_debit_mandate_id is None:
            Payment.objects.filter(pk=payment.pk, direct_debit_mandate__isnull=True).update(
                direct_debit_mandate=mandate
            )
            payment.direct_debit_mandate = mandate
        if payment.provider_creation_status == Payment.PROVIDER_CREATION_SUBMITTED:
            return "pending_exists"

        shop_domain = tenant.get_shop_domain()
        base = host_url(shop_domain) if shop_domain else settings.SITE_URL.rstrip("/")
        mollie_payment = service.client.payments.create(
            {
                "amount": {"currency": "EUR", "value": f"{amount:.2f}"},
                "description": f"Factuur {invoice.invoice_number} {tenant.name}",
                "webhookUrl": f"{base}/api/payments/invoice-webhook/",
                "sequenceType": "recurring",
                "customerId": customer.mollie_customer_id,
                "mandateId": mandate.mollie_mandate_id,
                "metadata": {
                    "invoice_number": invoice.invoice_number,
                    "payment_intent_id": payment.pk,
                    "payment_intent_key": intent_key,
                },
            },
            idempotency_key=intent_key,
        )
    except PaymentIntentConflict:
        return "pending_exists"
    except Exception as exc:  # noqa: BLE001 - fout per klant; de ronde gaat door
        if payment is not None:
            if _is_definitive_provider_rejection(exc):
                mark_payment_intent_rejected(payment)
            else:
                mark_payment_intent_ambiguous(payment)
        logger.warning(
            "invoice_direct_debit_failed",
            extra={"invoice": invoice.invoice_number, "fout": str(exc)},
        )
        return "error"

    try:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment.pk)
            if payment.mollie_payment_id and payment.mollie_payment_id != mollie_payment.id:
                raise PaymentIntentConflict("De provider gaf twee ids voor dezelfde incassopoging.")
            payment.mollie_payment_id = mollie_payment.id
            payment.paid_at = None
            payment.save(update_fields=["mollie_payment_id", "paid_at", "updated_at"])
            mark_payment_intent_submitted(payment)
    except Exception as exc:  # noqa: BLE001 - provideracceptatie blijft herneembaar
        try:
            mark_payment_intent_ambiguous(payment)
        except Exception:  # noqa: BLE001 - oorspronkelijke fout blijft leidend
            pass
        logger.warning(
            "invoice_direct_debit_store_response_failed",
            extra={"invoice": invoice.invoice_number, "fout": str(exc)},
        )
        return "error"

    logger.info(
        "invoice_direct_debit_charged",
        extra={"invoice": invoice.invoice_number, "amount": str(amount)},
    )
    return "charged"


def adopt_lost_direct_debit_response(tenant: Tenant, mollie_payment: Any) -> Payment | None:
    """Koppel een webhook aan de vooraf gereserveerde intentie van deze tenant."""
    metadata = getattr(mollie_payment, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    intent_id = metadata.get("payment_intent_id")
    intent_key = str(metadata.get("payment_intent_key") or "")
    provider_id = str(getattr(mollie_payment, "id", "") or "")
    if not intent_id or not intent_key or not provider_id:
        return None

    with transaction.atomic():
        payment = (
            Payment.objects.select_for_update()
            .filter(
                pk=intent_id,
                intent_tenant_id=tenant.pk,
                invoice__tenant=tenant,
                idempotency_key=intent_key,
                direct_debit_mandate__isnull=False,
            )
            .exclude(provider_creation_status="")
            .select_related("invoice", "invoice__tenant")
            .first()
        )
        if payment is None:
            return None
        if payment.mollie_payment_id and payment.mollie_payment_id != provider_id:
            return None
        payment.mollie_payment_id = provider_id
        payment.provider_creation_status = Payment.PROVIDER_CREATION_SUBMITTED
        payment.save(update_fields=["mollie_payment_id", "provider_creation_status", "updated_at"])
    return payment


def _is_definitive_provider_rejection(exc: Exception) -> bool:
    """Alleen een aantoonbare, niet-herneembare 4xx opent een nieuwe poging."""
    if not isinstance(exc, ResponseError):
        return False
    status_value = getattr(exc, "status", None)
    if not isinstance(status_value, int | str):
        return False
    try:
        status = int(status_value)
    except ValueError:
        return False
    return 400 <= status < 500 and status not in (408, 409, 425, 429)
