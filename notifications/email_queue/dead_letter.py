"""Capture-service voor de pre-send dead-letter-store.

Eén functie: `record_failed_email()`. De Celery-task roept deze aan zodra een mail
terminaal mislukt vóór Mailgun (COMMIT_2), zodat een drop een blijvende rij wordt
i.p.v. een vluchtige Sentry-fout. Bewust hier en niet in `notifications/services.py`
(legacy, >500 regels).
"""

from __future__ import annotations

from typing import Any

from notifications.models import FailedOutboundEmail


def record_failed_email(
    *,
    tenant_id: int,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, Any],
    idempotency_key: str,
    failure_reason: str,
) -> FailedOutboundEmail:
    """Leg een niet-verstuurde mail vast; idempotent en fail-closed.

    Waarheids-contract:
    - Retourneert altijd de dead-letter-rij voor deze `idempotency_key`.
    - Idempotent in rijen: een tweede aanroep met dezelfde `idempotency_key`
      levert dezelfde rij op en maakt er geen tweede (de DB-unieke
      `idempotency_key` is de harde garantie).
    - **Een herhaalde mislukking heropent de rij.** `resolved_at` gaat terug naar
      None, `attempts` telt op en `failure_reason` wordt de nieuwste. Zonder dat
      blijft een rij dicht die een eerdere resend als opgelost markeerde: die vlag
      betekent "opnieuw aangeboden", niet "bezorgd", en een mislukking daarna
      maakte de mail permanent onherstelbaar (geen tweede rij door de unieke key,
      geen knop meer door de resolved-check). Zie
      `notifications/services/dead_letter_resend.py`.
    - De lookup scoopt op `(tenant_id, idempotency_key)`, zodat de capture nooit
      een rij van een andere tenant raakt (defense-in-depth bovenop de unieke key,
      veilig omdat de key altijd een globaal-unieke entiteit-PK bevat).
    - Fail-closed: ontbrekende `tenant_id` of `idempotency_key` is een
      programmeerfout en gooit `ValueError` i.p.v. een halve rij te schrijven.
    """
    if not tenant_id:
        raise ValueError("record_failed_email: tenant_id is verplicht")
    if not idempotency_key:
        raise ValueError("record_failed_email: idempotency_key is verplicht")

    row, created = FailedOutboundEmail.objects.get_or_create(
        tenant_id=tenant_id,
        idempotency_key=idempotency_key,
        defaults={
            "mail_type": mail_type,
            "recipient": recipient,
            "context_ids": context_ids,
            "failure_reason": failure_reason,
            "attempts": 1,
        },
    )
    if not created:
        # Deze mail is opnieuw gestrand. `defaults` gelden alleen bij aanmaken,
        # dus zonder deze tak blijft een `resolved_at` van een eerdere resend
        # staan en sluit de rij zichzelf af op het moment dat hij juist faalt.
        row.resolved_at = None
        row.attempts += 1
        row.failure_reason = failure_reason
        row.save(update_fields=["resolved_at", "attempts", "failure_reason"])
    # audit: geen gebruikersactie - automatische dead-letter-capture
    return row
