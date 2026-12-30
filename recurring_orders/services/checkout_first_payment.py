"""De checkoutbetaling als eerste incassobetaling (Mollie first payment).

Kiest een klant in de checkout een vaste bestelling met automatische incasso en
heeft hij nog geen lopende machtiging, dan is de iDEAL-betaling van deze eerste
bestelling meteen de machtiging. Een gast krijgt een machtiging op
``awaiting_activation`` (telt nergens mee tot de klik in de mail), een ingelogde
klant een machtiging op ``pending``.

Volgorde (race-vrij): eerst het Mollie-klant-id, dan in één korte transactie
machtiging plus Payment-record met de koppeling ``first_payment``, pas daarna de
Mollie-call. Zo vindt een snelle webhook de machtiging altijd via
``payment.mandate_request``.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.logging import get_logger
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import ensure_mollie_customer, open_mandate_for
from recurring_orders.models import INTENT_STATUS_PENDING, RecurringCheckoutIntent
from recurring_orders.services.mandate import PAYMENT_METHOD_DIRECT_DEBIT, log_mandate_activity

if TYPE_CHECKING:
    from orders.models import Order
    from payments.services import PaymentService

logger = get_logger(__name__)


def checkout_needs_first_payment(intent: RecurringCheckoutIntent | None) -> bool:
    """Wordt de checkoutbetaling van deze intentie de eerste incassobetaling?

    Waarheids-contract: ``True`` alleen voor een ``pending`` incasso-intentie van een
    gast (nooit hergebruik, besluit B3), of van een ingelogde klant zonder lopende
    machtiging. Een klant met een eigen geldige of wachtende machtiging betaalt
    gewoon; de herhaling gebruikt dan zijn bestaande machtiging. Muteert niets.
    """
    if intent is None or intent.status != INTENT_STATUS_PENDING:
        return False
    if intent.payment_method != PAYMENT_METHOD_DIRECT_DEBIT:
        return False
    if intent.requires_activation:
        return True
    return open_mandate_for(intent.customer) is None


def start_checkout_first_payment(
    *,
    service: PaymentService,
    order: Order,
    intent: RecurringCheckoutIntent,
    redirect_url: str,
    webhook_url: str,
) -> tuple[Payment, str] | None:
    """Start de iDEAL-betaling die de machtiging vastlegt.

    Waarheids-contract:
    - Machtiging en Payment staan gekoppeld in de database vóór de Mollie-call.
    - Het toestemmingsbewijs van de intentie gaat mee naar de machtiging
      (``confirmation_snapshot``, ``confirmed_ip``).
    - Mislukt de Mollie-call, dan staat de machtiging op ``failed`` en gaat de
      fout door naar de aanroeper (het bestaande foutpad van de checkout).
    - ``None``: een lopende machtiging van deze klant ontstond net tussendoor
      (partial unique). Er is dan niets aangemaakt; de aanroeper start een gewone
      betaling.
    """
    mollie_customer_id = ensure_mollie_customer(intent.customer, order.tenant)
    prepared = _prepare_first_payment(order, intent)
    if prepared is None:
        return None
    mandate, payment = prepared
    try:
        return service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            sequence_type="first",
            mollie_customer_id=mollie_customer_id,
            method="ideal",
            payment=payment,
        )
    except Exception as exc:
        _mark_failed(mandate, exc)
        raise


def _prepare_first_payment(
    order: Order, intent: RecurringCheckoutIntent
) -> tuple[DirectDebitMandate, Payment] | None:
    status = (
        DirectDebitMandate.STATUS_AWAITING_ACTIVATION
        if intent.requires_activation
        else DirectDebitMandate.STATUS_PENDING
    )
    try:
        with transaction.atomic():
            mandate = DirectDebitMandate.objects.create(
                tenant=order.tenant,
                customer=intent.customer,
                status=status,
                confirmation_snapshot=intent.consent_snapshot,
                confirmed_ip=intent.consent_ip,
            )
            payment = Payment.objects.create(order=order, amount=order.total, status="pending")
            mandate.first_payment = payment
            mandate.save(update_fields=["first_payment", "updated_at"])
    except IntegrityError:
        logger.warning("checkout_first_payment_open_mandate_race", intent_id=intent.pk)
        return None
    log_mandate_activity(mandate, None, "recurring_mandate_checkout_first_payment")
    return mandate, payment


def _mark_failed(mandate: DirectDebitMandate, exc: Any) -> None:
    mandate.status = DirectDebitMandate.STATUS_FAILED
    mandate.last_failure_at = timezone.now()
    mandate.last_failure_reason = "De eerste betaling kon niet bij Mollie worden gestart."
    mandate.save(update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"])
    logger.error("checkout_first_payment_failed", mandate_id=mandate.pk, error=type(exc).__name__)
