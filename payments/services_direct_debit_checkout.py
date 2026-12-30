"""Webhook-uitkomst van een eerste incassobetaling die in de checkout begon.

Twee soorten eerste betalingen komen via ``payment.mandate_request`` binnen: die
van de bestaande bevestigroute (de bakker vroeg de machtiging aan, de klant
bevestigde via de mail) en die uit de webshop-checkout (de klant koos zelf een
vaste bestelling met incasso). Deze module behandelt alleen de tweede soort.

- Gast (``awaiting_activation``): betaald slaat alleen het Mollie-mandaat-id op.
  Geen account, geen actieve herhaling, geen mail: dat komt pas na de klik in de
  mail (R1: account alleen na mailbox-bewijs).
- Mislukt, verlopen of geannuleerd: de machtiging gaat op ``failed``. De gewone
  "betaling mislukt"-mail en de retry-pagina blijven werken, want een losse
  herbetaling is hier geen probleem: de order is gewoon een bestelling.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone

from core.logging import get_logger

logger = get_logger(__name__)

AWAITING_RECORDED = "awaiting_recorded"
AWAITING_NO_MANDATE_ID = "awaiting_no_mandate_id"
AWAITING_MISMATCH = "awaiting_mismatch"


def is_checkout_first_payment(payment: Any) -> bool:
    """Hoort deze eerste betaling bij een vaste bestelling uit de checkout?

    Waarheids-contract: waar als de order van de betaling een checkout-herhaalwens
    heeft. Een eerste bestelling uit de bestaande bevestigroute heeft die nooit.
    Muteert niets.
    """
    from recurring_orders.models import RecurringCheckoutIntent

    order_id = getattr(payment, "order_id", None)
    if order_id is None:
        return False
    return bool(
        # tenant-unscoped: unieke order-pk van een betaling die de webhook al tenant-veilig ophaalde.
        RecurringCheckoutIntent.objects.filter(source_order_id=order_id).exists()
    )


@transaction.atomic
def record_awaiting_mandate_id(payment: Any, mollie_payment: Any) -> str:
    """Betaalde gast-machtiging: bewaar het Mollie-mandaat-id, verder niets.

    Waarheids-contract:
    - Het id komt uit het bij Mollie OPGEHAALDE payment-object, nooit uit de
      webhook-body (zelfde regel als ``activate_mandate``).
    - De status blijft ``awaiting_activation``: er ontstaat geen account, er gaat
      geen herhaling aan en er gaat geen mail uit.
    - Idempotent: een tweede webhook met hetzelfde id doet niets; een ander id
      overschrijft het eerste nooit.
    - Geen id van Mollie: machtiging ``failed`` plus een melding voor de bakker.
    """
    from payments.models import DirectDebitMandate
    from payments.services_direct_debit import _alert_no_mandate

    # Vers en gelockt: een in het geheugen verouderd object mag een eerder vastgelegd
    # id nooit overschrijven.
    cached = payment.mandate_request
    mandate = (
        DirectDebitMandate.objects.for_tenant(cached.tenant).select_for_update().get(pk=cached.pk)
    )
    order = payment.order
    if order is not None and order.tenant_id != mandate.tenant_id:
        logger.warning("awaiting_mandate_tenant_mismatch", mandate_id=mandate.pk)
        return AWAITING_MISMATCH

    mandate_id = str(getattr(mollie_payment, "mandate_id", None) or "")
    if not mandate_id:
        mandate.status = DirectDebitMandate.STATUS_FAILED
        mandate.last_failure_at = timezone.now()
        mandate.last_failure_reason = "Mollie gaf geen machtiging terug bij de eerste betaling."
        mandate.save(
            update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"]
        )
        _alert_no_mandate(mandate)
        return AWAITING_NO_MANDATE_ID

    if mandate.mollie_mandate_id and mandate.mollie_mandate_id != mandate_id:
        logger.warning("awaiting_mandate_id_differs", mandate_id=mandate.pk)
    elif not mandate.mollie_mandate_id:
        # audit: geen gebruikersactie - webhook legt het Mollie-id vast; activatie volgt na de klik.
        mandate.mollie_mandate_id = mandate_id
        mandate.save(update_fields=["mollie_mandate_id", "updated_at"])
    return AWAITING_RECORDED


def fail_checkout_first_payment(payment: Any) -> bool:
    """Mislukte eerste betaling uit de checkout: machtiging op ``failed``.

    Waarheids-contract: alleen voor een checkout-betaling met een machtiging op
    ``pending`` of ``awaiting_activation``; al het andere blijft onaangeroerd (de
    bestaande bevestigroute houdt zijn eigen herstelpad). ``True`` als er iets
    veranderde. De herhaalwens zelf wordt elders afgewezen
    (``schedule_checkout_intent_outcome``).
    """
    from payments.models import DirectDebitMandate

    mandate = getattr(payment, "mandate_request", None)
    if mandate is None or not is_checkout_first_payment(payment):
        return False
    if mandate.status not in (
        DirectDebitMandate.STATUS_PENDING,
        DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
    ):
        return False
    # audit: geen gebruikersactie - webhook-uitkomst van de eerste betaling.
    mandate.status = DirectDebitMandate.STATUS_FAILED
    mandate.last_failure_at = timezone.now()
    mandate.last_failure_reason = "De eerste betaling is niet gelukt."
    mandate.save(update_fields=["status", "last_failure_at", "last_failure_reason", "updated_at"])
    logger.info("checkout_first_payment_mandate_failed", mandate_id=mandate.pk)
    return True
