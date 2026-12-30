"""Public API voor de email-queue: `enqueue()`.

Plaatst een Celery-task in de broker. Caller geeft alleen IDs en het mail-type;
de worker reconstrueert de email-context via DB-lookup. NOOIT volledige klant-
gegevens als task-arg (lekt via Redis en de worker-logs).

Idempotency: caller geeft een korte key (bv. `"ready-for-pickup:42:2026-05-12T10:00"`);
`enqueue()` prefixt automatisch met `tenant_id` voor multi-tenant isolatie.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings

from notifications.communication_models import CommunicationContext, normalize_recipient
from notifications.email_queue.render_language import CONTEXT_REF_KEY, LEGACY_LANGUAGE
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY, send_email_task


def _met_contextreferentie(
    tenant_id: int,
    mail_type: str,
    recipient: str,
    idempotency_key: str,
    context_ids: dict[str, Any],
    communication_context: CommunicationContext | None,
) -> dict[str, Any]:
    """Voeg de contextreferentie toe, of weiger fail-closed vóór enqueue (COMMIT_69).

    De referentie gaat alleen mee als de uitrolvlag aan staat (alle workers kennen haar,
    COMMIT_68). Staat de vlag uit, dan mag alleen een NL-context: een oude worker rendert
    NL, dus een FR-mail zou in de verkeerde taal gaan en wordt geweigerd. De context moet
    van deze tenant, dit event (dezelfde `idempotency_key`, of een bounce-retrysleutel van
    precies dit event, COMMIT_73) en deze ontvanger zijn.
    """
    from notifications.services.bounce_identity import is_retry_key_for

    if CONTEXT_REF_KEY in context_ids:
        raise ValueError("enqueue: contextreferentie alleen via communication_context")
    if communication_context is None:
        return context_ids
    if (
        communication_context.tenant_id != tenant_id
        or (
            communication_context.event_key != idempotency_key
            and not is_retry_key_for(communication_context, mail_type, idempotency_key)
        )
        or communication_context.recipient != normalize_recipient(recipient)
    ):
        raise ValueError("enqueue: communicatiecontext hoort niet bij deze mail")
    if not getattr(settings, "MAIL_CONTEXT_EMISSION", False):
        if communication_context.language != LEGACY_LANGUAGE:
            raise ValueError("enqueue: niet-NL-mail vereist MAIL_CONTEXT_EMISSION")
        return context_ids
    return {**context_ids, CONTEXT_REF_KEY: communication_context.pk}


def enqueue(
    tenant_id: int,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    idempotency_key: str,
    countdown: float = 0.0,
    mail_classification: str = "transactional",
    newsletter_consent_id: int | None = None,
    communication_context: CommunicationContext | None = None,
) -> None:
    """Dispatch een mail-send-task naar de Celery-queue.

    Args:
        tenant_id: PK van de tenant waaronder de mail valt.
        mail_type: registry-sleutel; moet bestaan in MAIL_TYPE_REGISTRY.
        recipient: ontvanger-emailadres.
        context_ids: dict van ID-velden die de renderer nodig heeft
            (bv. `{"order_id": 42}`). Geen volledige klantdata.
        idempotency_key: korte sleutel uniek per logische mail-event.
            Wordt automatisch met `tenant_id` geprefixed door de task.
        countdown: vertraging in seconden voor de task start. >0 spreidt een
            ochtendbatch zodat niet alle mails op dezelfde ms de rate-limiter
            (en Redis) raken. 0 = direct (default).
        communication_context: vastgelegde taal en context van dit event voor deze
            ontvanger (COMMIT_67); zie `_met_contextreferentie`. Zonder: oude NL-payload.

    Raises:
        ValueError: als `mail_type` niet in de registry zit, als de recipient
            leeg is, of als de idempotency_key leeg is. Fail-closed: liever
            een 500 in de caller dan een stille skip in de worker.
    """
    if not recipient:
        raise ValueError("enqueue: recipient mag niet leeg zijn")
    if not idempotency_key:
        raise ValueError("enqueue: idempotency_key mag niet leeg zijn")
    if mail_type not in MAIL_TYPE_REGISTRY:
        raise ValueError(
            f"enqueue: onbekend mail_type '{mail_type}'. "
            f"Beschikbaar: {sorted(MAIL_TYPE_REGISTRY)}"
        )
    context_ids = _met_contextreferentie(
        tenant_id, mail_type, recipient, idempotency_key, context_ids, communication_context
    )

    if mail_classification == "broadcast":
        context_ids = {
            **context_ids,
            "broadcast": 1,
            "newsletter_consent_id": newsletter_consent_id,
        }
    task_kwargs = {
        "tenant_id": tenant_id,
        "mail_type": mail_type,
        "recipient": recipient,
        "context_ids": context_ids,
        "idempotency_key": idempotency_key,
    }
    if mail_classification != "transactional":
        task_kwargs.update(
            mail_classification=mail_classification, newsletter_consent_id=newsletter_consent_id
        )
    try:
        if countdown > 0:
            send_email_task.apply_async(kwargs=task_kwargs, countdown=countdown)
        else:
            send_email_task.delay(**task_kwargs)
    except Exception as exc:
        # Publicatie kan falen voordat Celery een task heeft. Gebruik hetzelfde
        # duurzame vangnet als een worker-fout; de oorspronkelijke fout blijft
        # zichtbaar voor de caller. Order-callbacks draaien hier na DB-commit.
        send_email_task.on_failure(
            exc,
            task_id="publish-failed",
            args=(),
            kwargs=task_kwargs,
            einfo=None,
        )
        raise
