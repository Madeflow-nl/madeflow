"""Helpers voor status-gedreven klantmails via de email-queue (C7b).

Stuurt de status-mails (betaling mislukt, verzonden, geannuleerd, bakker-melding)
via de queue (garantie + dead-letter) i.p.v. de directe `send_*`. Die directe
functies blijven bestaan voor resend/fallback; alleen de status-triggers in
`order_status.py` zijn omgelegd.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from orders.services._order_confirmation_email import enqueue_klantmail

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


def enqueue_payment_failed(order: Order) -> None:
    """Enqueue de 'betaling mislukt'-mail (klant) na transactie-commit.

    Stabiele key per order (`payment-failed:<id>`). De retry-link wordt in de
    renderer herbouwd uit `order.tracking_token` (geen request nodig).
    """
    if not order.customer_id or not order.customer.email:
        logger.warning("payment_failed_skipped_no_recipient", order_number=order.order_number)
        return

    # Eerste bestelling van een machtiging: bewust geen "betaling mislukt"-mail.
    # De retry-link daarin maakt een losse betaling, en daar komt nooit een
    # machtiging uit. De klant krijgt in plaats daarvan de bevestiglink opnieuw.
    from payments.services_direct_debit import is_mandate_first_order

    if is_mandate_first_order(order):
        logger.info("payment_failed_skipped_mandate_order", order_number=order.order_number)
        return

    order_id = order.pk
    recipient = order.customer.email

    transaction.on_commit(
        lambda: enqueue_klantmail(
            order, "payment_failed", recipient, f"payment-failed:{order_id}", enqueue
        ),
        robust=True,
    )


def enqueue_order_shipped(order: Order) -> None:
    """Enqueue de 'bestelling onderweg'-mail (klant) na transactie-commit."""
    if not order.customer_id or not order.customer.email:
        logger.warning("order_shipped_skipped_no_recipient", order_number=order.order_number)
        return

    order_id = order.pk
    recipient = order.customer.email

    transaction.on_commit(
        lambda: enqueue_klantmail(
            order, "order_shipped", recipient, f"order-shipped:{order_id}", enqueue
        ),
        robust=True,
    )


def enqueue_order_cancelled(order: Order) -> None:
    """Enqueue de 'bestelling geannuleerd'-mail (klant) na transactie-commit.

    Alleen de mailweg: de dagomzet-correctie bij annulering loopt apart
    (`_handle_daily_revenue_correction`) en wordt hier niet geraakt.
    """
    if not order.customer_id or not order.customer.email:
        logger.warning("order_cancelled_skipped_no_recipient", order_number=order.order_number)
        return

    order_id = order.pk
    recipient = order.customer.email

    transaction.on_commit(
        lambda: enqueue_klantmail(
            order, "order_cancelled", recipient, f"order-cancelled:{order_id}", enqueue
        ),
        robust=True,
    )


def enqueue_new_order_notification(order: Order) -> None:
    """Enqueue de 'nieuwe bestelling'-melding naar de bakker na transactie-commit.

    Geen klantmail: de ontvanger is de bakkerij (`tenant.notification_email`, val
    terug op `settings.BAKERY_NOTIFICATION_EMAIL`). Respecteert
    `notification_preference` via `_should_send_baker_email`; bij ontbrekend adres
    of voorkeur 'inbox' wordt niets geenqueued (mirror van
    `send_new_order_notification`).
    """
    from django.conf import settings

    from notifications.services import _should_send_baker_email

    tenant = order.tenant
    bakery_email = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakery_email:
        logger.warning("baker_notification_skipped_no_email", order_number=order.order_number)
        return
    if not _should_send_baker_email(tenant):
        logger.info("baker_notification_skipped_preference", order_number=order.order_number)
        return

    tenant_id = order.tenant_id
    order_id = order.pk
    key = f"new-order-baker:{order_id}"

    def _baker() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Gedeelde bakkerijmailbox, geen persoon: tenantstandaard, nooit de klant- of
        # ordertaal (ontvangerregel COMMIT_67/74).
        context = context_voor_queue(tenant=tenant, event_key=key, recipient=bakery_email)
        enqueue(
            tenant_id=tenant_id,
            mail_type="bakery_new_order",
            recipient=bakery_email,
            context_ids={"order_id": order_id},
            idempotency_key=key,
            communication_context=context,
        )

    transaction.on_commit(_baker, robust=True)
