"""Helper voor ready-for-pickup email-enqueue via de email-queue.

Extracted uit `OrderStatusService._send_ready_for_pickup_email` om
`order_status.py` binnen het file-size-budget te houden (ADR-0001).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.logging import get_logger
from gifts.services.mail_policy import gift_suppresses_mail
from notifications.email_queue.enqueue import enqueue

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)

# Ochtendbatch-spreiding: orders die ~tegelijk op "klaar" gaan zouden anders
# allemaal op dezelfde ms de rate-limiter + Redis raken. We spreiden de start
# deterministisch op order-PK (geen random: testbaar + stabiel per order, dus
# een task-retry/re-enqueue verschuift de mail niet). De rate-limiter pacet
# daarna het echte tempo; dit vlakt alleen de eerste piek af.
_BATCH_SPREAD_BUCKETS = 20
_BATCH_SPREAD_STEP_SEC = 0.5


def enqueue_ready_for_pickup(order: Order) -> None:
    """Enqueue ready-for-pickup email na transactie-commit.

    Voorkomt dat een Mailgun-rate-limit de DB-rollback triggert (bug
    2026-05-09) en dat een trage Mailgun-call lock-contention veroorzaakt.

    Idempotency-key bevat `order.updated_at` (door `auto_now=True` net
    geüpdatet door de status-save). Bij task-retry: zelfde key (geen
    dubbel mailen). Bij volgende status-transitie: nieuwe key (correct).

    De cadeautoets (gifts/services/mail_policy.py) laat deze mail sinds het besluit
    van 26 sep 2026 ook voor cadeauorders door; hij blijft staan als vangnet voor
    elk type in de beleidslijst. De toets draait na de
    commit (actuele binding, geen extra query in de statustransactie).
    """
    if not order.customer_id or not order.customer.email:
        logger.warning("ready_for_pickup_skipped_no_recipient", order_number=order.order_number)
        return

    tenant_id = order.tenant_id
    order_id = order.pk
    order_number = order.order_number
    recipient = order.customer.email
    idempotency_key = f"ready-for-pickup:{order_id}:{order.updated_at.isoformat()}"
    spread_countdown = (order_id % _BATCH_SPREAD_BUCKETS) * _BATCH_SPREAD_STEP_SEC

    def _enqueue_unless_gift() -> None:
        from notifications.services.communication_context import context_voor_queue

        if gift_suppresses_mail(tenant_id, order_id, "ready_for_pickup"):
            logger.info("ready_for_pickup_skipped_gift_order", order_number=order_number)
            return
        # Taal van de order, vast per event en ontvanger (COMMIT_75); spreiding blijft gelijk.
        context = context_voor_queue(
            tenant=order.tenant,
            event_key=idempotency_key,
            recipient=recipient,
            order=order,
            customer=order.customer,
        )
        enqueue(
            tenant_id=tenant_id,
            mail_type="ready_for_pickup",
            recipient=recipient,
            context_ids={"order_id": order_id},
            idempotency_key=idempotency_key,
            countdown=spread_countdown,
            communication_context=context,
        )

    transaction.on_commit(_enqueue_unless_gift)
