"""Helper voor orderbevestiging-enqueue via de email-queue (C7a).

Stuurt de creatie-bevestiging (niet-on-account) via de queue (garantie +
dead-letter) i.p.v. de directe `notifications.services.send_order_confirmation`.
Die directe functie BLIJFT bestaan voor de resend-knop en als fallback; alleen
de creatie-trigger in `order_status.py::_send_processing_emails` is omgelegd.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from django.db import transaction

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


def enqueue_klantmail(
    order: Order,
    mail_type: str,
    recipient: str,
    key: str,
    send: Callable[..., None] = enqueue,
) -> None:
    """Enqueue een ordermail aan de klant in de taal van de order (COMMIT_74).

    De context hoort bij dit event (`key`) en deze ontvanger; een retry krijgt dezelfde.
    `send` is de `enqueue` van de aanroepende module (bestaande tests patchen die).
    """
    from notifications.services.communication_context import context_voor_queue

    context = context_voor_queue(
        tenant=order.tenant,
        event_key=key,
        recipient=recipient,
        order=order,
        customer=order.customer,
    )
    send(
        tenant_id=order.tenant_id,
        mail_type=mail_type,
        recipient=recipient,
        context_ids={"order_id": order.pk},
        idempotency_key=key,
        communication_context=context,
    )


def enqueue_order_confirmation(order: Order) -> None:
    """Enqueue de orderbevestiging (klant) na transactie-commit.

    Idempotency-key is stabiel per order (`order-confirmation:<id>`): de
    atomaire `confirmation_email_sent_at`-guard in `_send_processing_emails`
    is de eerste dubbel-laag tegen dubbele mail, de queue-claim de tweede. Bij
    een task-retry dezelfde key (geen dubbele mail).

    Enqueue na commit (`transaction.on_commit`): rolt de order-transactie terug,
    dan geen mail. Geen recipient -> niets enqueuen (mirror van
    `send_order_confirmation`, dat dan ook niets verstuurt).
    """
    if not order.customer_id or not order.customer.email:
        logger.warning("order_confirmation_skipped_no_recipient", order_number=order.order_number)
        return

    order_id = order.pk
    recipient = order.customer.email
    idempotency_key = f"order-confirmation:{order_id}"

    # robust=True: de order staat al vast als deze hook draait. Een mislukte
    # publicatie ligt in het dead-letter-vangnet van `enqueue`; liet de hook de
    # fout doorlopen, dan meldde de balie "mislukt" en volgde een dubbele order.
    transaction.on_commit(
        lambda: enqueue_klantmail(order, "order_confirmation", recipient, idempotency_key, enqueue),
        robust=True,
    )


def enqueue_order_confirmation_on_account(order: Order) -> None:
    """Enqueue de zakelijke (on-account) orderbevestiging na transactie-commit.

    Eigen stabiele key (`order-confirmation-account:<id>`) zodat hij niet botst
    met de standaard-bevestiging. De atomaire `confirmation_email_sent_at`-guard
    in `_send_processing_emails` is de eerste dubbel-laag tegen dubbele mail, de
    queue-claim de tweede. Geen recipient -> niets enqueuen (mirror van
    `send_order_confirmation_on_account`, dat dan ook niets verstuurt).
    """
    if not order.customer_id or not order.customer.email:
        logger.warning(
            "order_confirmation_on_account_skipped_no_recipient",
            order_number=order.order_number,
        )
        return

    order_id = order.pk
    recipient = order.customer.email
    idempotency_key = f"order-confirmation-account:{order_id}"

    transaction.on_commit(
        lambda: enqueue_klantmail(
            order, "order_confirmation_on_account", recipient, idempotency_key, enqueue
        ),
        robust=True,
    )


def enqueue_order_payment_request(order: Order, *, link_id: str = "") -> None:
    """Enqueue de betaalverzoek-mail (bestelbevestiging + "Betaal nu"-knop).

    Eigen stabiele key (`order-payment-request:<id>`) los van de standaard-
    bevestiging, zodat het betaalverzoek (bij order-create) niet dedupet tegen de
    bevestiging na betaling. Geen recipient -> niets enqueuen (mirror van de
    andere order-mail-enqueues). Enqueue na commit: rolt de order-transactie
    terug, dan geen mail.

    ``link_id``: bij een opnieuw gestuurd betaalverzoek het id van de nieuwe
    Mollie-link. Die komt in de key, anders dedupet de wachtrij de nieuwe mail
    tegen de eerste en krijgt de klant de nieuwe link nooit (KRS-2026-3221).
    """
    if not order.customer_id or not order.customer.email:
        logger.warning(
            "order_payment_request_skipped_no_recipient", order_number=order.order_number
        )
        return

    order_id = order.pk
    recipient = order.customer.email
    idempotency_key = f"order-payment-request:{order_id}"
    if link_id:
        idempotency_key = f"{idempotency_key}:{link_id}"

    transaction.on_commit(
        lambda: enqueue_klantmail(
            order, "order_payment_request", recipient, idempotency_key, enqueue
        ),
        robust=True,
    )
