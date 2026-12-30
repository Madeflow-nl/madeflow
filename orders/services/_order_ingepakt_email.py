"""De ingepakt-mail in de queue zetten (docs/features/verzendkoppeling.md, "Mails bij verzenden")."""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


def ingepakt_mail_aan(order: Order) -> bool:
    """Stuurt deze bakkerij de ingepakt-mail? Standaard ja (geen instelling = aan)."""
    from notifications.models import Verzendmails

    instelling = Verzendmails.objects.for_tenant(order.tenant).first()
    return instelling is None or instelling.ingepakt_aan


def enqueue_order_ingepakt(order: Order) -> None:
    """Enqueue de ingepakt-mail na de commit; niets bij demo, mail uit of geen adres.

    Eén keer per order: de aanroeper (``markeer_ingepakt``) roept dit alleen aan als hij
    ``ingepakt_op`` net zelf zette; de idempotency-key vangt een dubbele queue-run.
    """
    # audit: geen gebruikersactie - mail-bijwerking van markeer_ingepakt, die logt al
    if order.tenant.is_demo or not ingepakt_mail_aan(order):
        return
    if not order.customer_id or not order.customer.email:
        logger.warning("order_ingepakt_skipped_no_recipient", order_number=order.order_number)
        return
    from orders.services._order_confirmation_email import enqueue_klantmail

    recipient = order.customer.email
    key = f"order-ingepakt:{order.pk}"
    # Taal van de order, vast per event en ontvanger (COMMIT_75).
    transaction.on_commit(
        lambda: enqueue_klantmail(order, "order_ingepakt", recipient, key, enqueue)
    )
