"""De losse mails van een vaste bestelling als gast in de queue zetten.

Herinnering (cron, COMMIT_15), staat aan (na de klik) en niet gestart (cron). Na
commit, met een stabiele sleutel per wens (de herinnering per stempel), zodat een
rollback of een dubbele aanroep nooit een mail oplevert over iets dat niet gebeurde.
De link maakt de renderer op verzendmoment.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from django.db import transaction

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from recurring_orders.models import RecurringCheckoutIntent

logger = get_logger(__name__)

MAIL_REMINDER = "reminder"
MAIL_DONE = "done"
MAIL_NOT_STARTED = "not_started"
_KINDS = frozenset({MAIL_REMINDER, MAIL_DONE, MAIL_NOT_STARTED})


def enqueue_guest_activation_mail(intent: RecurringCheckoutIntent, kind: str) -> bool:
    """Zet één mail voor deze wens in de queue, na commit.

    Waarheids-contract: ``False`` zonder e-mailadres of bij een onbekende soort (dan
    gebeurt er niets). Sleutel: ``guest-activation-<soort>:<wens>``, bij de herinnering
    aangevuld met de stempel, zodat een nieuwe herinnering met een nieuwe link nooit
    tegen een oude dedupliceert. Muteert niets.
    """
    email = (intent.customer.email or "").strip()
    if kind not in _KINDS or not email:
        logger.warning("guest_activation_mail_skipped", intent_id=intent.pk, kind=kind)
        return False
    key = f"guest-activation-{kind}:{intent.pk}"
    if kind == MAIL_REMINDER:
        key = f"{key}:{intent.activation_stamp}"
    transaction.on_commit(lambda: _enqueue(intent, kind, email, key))
    return True


def _enqueue(intent: RecurringCheckoutIntent, kind: str, email: str, key: str) -> None:
    """Na commit: vaste context in de taal van de bronorder, ook bij een latere klik (C78)."""
    from notifications.services.communication_context import context_voor_queue

    context = context_voor_queue(
        tenant=intent.tenant,
        event_key=key,
        recipient=email,
        order=intent.source_order,
        customer=intent.customer,
    )
    enqueue(
        tenant_id=intent.tenant_id,
        mail_type=f"recurring_activation_{kind}",
        recipient=email,
        context_ids={"intent_id": intent.pk},
        idempotency_key=key,
        communication_context=context,
    )
