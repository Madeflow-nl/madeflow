"""Snoeit ActivityLog-entries ouder dan de bewaartermijn (12 maanden).

Default dry-run (alleen tellen + rapporteren). Met ``--apply`` wordt batchgewijs
verwijderd, zodat er geen lange tabel-lock ontstaat. AuditLog (de financiele audit-
trail) blijft buiten schot: alleen ActivityLog heeft een besloten bewaartermijn
(besluit 2026-06-12). De run logt via de structured logger - het is een
platform-brede maintenance-cron, niet een tenant-actie, dus geen ``log_activity``.

Maandelijkse cron-regel staat in ``scripts/crontab``.
"""

from __future__ import annotations

from argparse import ArgumentParser
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.logging import get_logger
from core.models.activity import ActivityLog

logger = get_logger(__name__)

RETENTION_DAYS = 365  # 12 maanden (besluit 2026-06-12)
BATCH_SIZE = 1000  # batchgewijs verwijderen -> geen lange lock


class Command(BaseCommand):
    help = "Snoeit ActivityLog ouder dan 12 maanden (default dry-run; --apply om te verwijderen)."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Voer de verwijdering echt uit. Zonder deze vlag: alleen tellen (dry-run).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        apply_changes: bool = options["apply"]
        cutoff = timezone.now() - timedelta(days=RETENTION_DAYS)

        # tenant-unscoped: platform-brede retentie-cleanup over alle tenants (cron)
        total = ActivityLog.objects.filter(created_at__lt=cutoff).count()

        if not apply_changes:
            self.stdout.write(
                f"DRY-RUN: {total} ActivityLog-entries ouder dan {RETENTION_DAYS} dagen "
                f"(voor {cutoff:%Y-%m-%d}). Gebruik --apply om te verwijderen."
            )
            logger.info(
                "cleanup_old_activity_logs_dryrun",
                extra={"would_delete": total, "cutoff": cutoff.isoformat()},
            )
            return

        deleted = 0
        while True:
            # tenant-unscoped: platform-brede retentie-cleanup over alle tenants (cron)
            batch_ids = list(
                ActivityLog.objects.filter(created_at__lt=cutoff).values_list("pk", flat=True)[
                    :BATCH_SIZE
                ]
            )
            if not batch_ids:
                break
            # tenant-unscoped: platform-brede retentie-cleanup over alle tenants (cron)
            ActivityLog.objects.filter(pk__in=batch_ids).delete()
            deleted += len(batch_ids)

        self.stdout.write(f"Verwijderd: {deleted} ActivityLog-entries ouder dan {cutoff:%Y-%m-%d}.")
        logger.info(
            "cleanup_old_activity_logs_done",
            extra={"deleted": deleted, "cutoff": cutoff.isoformat()},
        )
