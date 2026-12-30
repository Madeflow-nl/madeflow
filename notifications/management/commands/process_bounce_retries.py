"""Sweep-command voor de transient-bounce auto-retry (COMMIT_6).

Gedraaid via cron (``*/15``, COMMIT_7): pakt due ``BounceRetry``-rijen op en zet
ze opnieuw uit via de email-queue, met een eigen idempotency-key per poging. Een
laatste pre-send-check (``should_still_send``) sluit een dubbele mail uit als er
inmiddels al bezorgd is of de order terminal is.

Idempotent: na het enqueuen zet de sweep ``next_attempt_at=None`` (de rij blijft
``SCHEDULED``). Een tweede sweep zonder nieuw bounce-/delivered-event vindt de rij
dus niet meer als due en enqueuet niet opnieuw. Pas een nieuwe bounce
(``schedule_bounce_retry`` telt de poging op + zet een nieuwe ``next_attempt_at``)
of een delivered (``resolve_bounce_retry`` -> ``RESOLVED``) verandert de staat.

Gebruik:

    python manage.py process_bounce_retries
    python manage.py process_bounce_retries --dry-run
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from notifications.models import BounceRetry
from notifications.services.bounce_retry import build_retry_key, should_still_send

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Verstuur due transient-bounce auto-retries via de email-queue."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon wat er zou gebeuren, zonder te enqueuen of de ledger te wijzigen.",
        )

    def handle(self, *args: Any, **options: dict[str, Any]) -> None:
        dry_run = bool(options.get("dry_run"))
        now = timezone.now()

        due = BounceRetry.objects.filter(
            status=BounceRetry.Status.SCHEDULED, next_attempt_at__lte=now
        ).select_related("communication_context")

        enqueued = 0
        resolved = 0
        for row in due:
            if not should_still_send(row):
                resolved += 1
                if not dry_run:
                    row.status = BounceRetry.Status.RESOLVED
                    row.next_attempt_at = None
                    row.save(update_fields=["status", "next_attempt_at", "updated_at"])
                continue

            key = build_retry_key(row)
            if key is None:
                # Subject niet meer te resolven: fail-closed, geen mail, ruim op.
                resolved += 1
                if not dry_run:
                    row.status = BounceRetry.Status.RESOLVED
                    row.next_attempt_at = None
                    row.save(update_fields=["status", "next_attempt_at", "updated_at"])
                continue

            if not dry_run:
                try:
                    # Zelfde vastgelegde context als de gebounced mail, zodat de retry
                    # in de oorspronkelijke taal gaat (COMMIT_73).
                    enqueue(
                        tenant_id=row.tenant_id,
                        mail_type=row.mail_type,
                        recipient=row.recipient,
                        context_ids=row.context_ids,
                        idempotency_key=key,
                        communication_context=row.communication_context,
                    )
                except ValueError:
                    if row.communication_context_id is None:
                        raise  # oud pad: gedrag ongewijzigd
                    # Fail-closed: geen mail in een verkeerde taal (bijv. vlag uit bij
                    # een niet-NL-context). Stop de retry zichtbaar in de logs.
                    logger.warning(
                        "bounce_retry_context_refused", row_id=row.pk, tenant_id=row.tenant_id
                    )
                    row.status = BounceRetry.Status.EXHAUSTED
                    row.next_attempt_at = None
                    row.save(update_fields=["status", "next_attempt_at", "updated_at"])
                    continue
            enqueued += 1
            if not dry_run:
                # Wacht op het volgende bounce-/delivered-event om door te tellen;
                # tot dan niet opnieuw oppakken (next_attempt_at None != due).
                row.next_attempt_at = None
                row.save(update_fields=["next_attempt_at", "updated_at"])

        logger.info(
            "process_bounce_retries_done",
            enqueued=enqueued,
            resolved=resolved,
            dry_run=dry_run,
        )
        self.stdout.write(
            f"Bounce-retries: {enqueued} opnieuw verstuurd, {resolved} opgelost"
            f"{' (dry-run)' if dry_run else ''}."
        )
