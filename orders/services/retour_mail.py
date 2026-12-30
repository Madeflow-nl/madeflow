"""Retourmails in de wachtrij zetten (docs/features/retour.md, Mails).

Alleen het moment en de idempotency-key; de tekst zit in de renderers
(``notifications/email_queue/_renderers_retour.py``). Na de commit, zodat een
teruggedraaide actie nooit een mail achterlaat.
"""

from __future__ import annotations

from django.db import transaction

from core.logging import get_logger
from orders.models import Retour

logger = get_logger(__name__)


def plan_retourmail(retour: Retour, mail_type: str) -> None:
    """Zet ``retour_aangemeld`` of ``retour_terugbetaald`` klaar; één per retour (idempotency-key)."""
    # audit: geen gebruikersactie - mail na een actie die zelf gelogd is
    email = retour.order.customer.email
    if not email:
        logger.warning(
            "retourmail_geen_email", extra={"retour_id": retour.pk, "mail_type": mail_type}
        )
        return
    tenant_id, retour_id = retour.tenant_id, retour.pk
    sleutel = f"{mail_type.replace('_', '-')}-{retour_id}"

    def _enqueue() -> None:
        from notifications.email_queue.enqueue import enqueue

        enqueue(
            tenant_id=tenant_id,
            mail_type=mail_type,
            recipient=email,
            context_ids={"retour_id": retour_id},
            idempotency_key=sleutel,
        )

    transaction.on_commit(_enqueue)
