"""Cron-command: verwijder geuploade recepten-import-bronbestanden na 90 dagen.

De keuze: het bronbestand wordt met onraadbare naam bewaard en daarna
opgeruimd. Het ``RecipeImport``-record blijft als lichte audit (status, wie,
wanneer, geparst resultaat); alleen het ``source_file`` verdwijnt uit de storage.

Gebruik::

    python manage.py purge_recipe_import_files
    python manage.py purge_recipe_import_files --dry-run

Idempotent (lege velden worden overgeslagen) en tenant-agnostisch: de
retentie-cron draait als operator-taak over alle tenants. Productie-cron-regel
staat in ``scripts/crontab``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from recipes.models_import import RecipeImport

logger = get_logger(__name__)

RETENTION_DAYS = 90


class Command(BaseCommand):
    help = "Verwijder recepten-import-bronbestanden ouder dan 90 dagen (record blijft)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Rapporteer wat zou verdwijnen zonder iets te verwijderen.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        cutoff = timezone.now() - timedelta(days=RETENTION_DAYS)
        # tenant-unscoped: retentie-cron is een operator-taak over alle tenants.
        # audit: geen gebruikersactie - systeem-cron, geen log_activity.
        stale = RecipeImport.objects.filter(created_at__lt=cutoff).exclude(source_file="")

        count = 0
        for recipe_import in stale.iterator():
            if not dry_run:
                recipe_import.source_file.delete(save=False)
                recipe_import.source_file = ""
                recipe_import.save(update_fields=["source_file"])
            count += 1

        verb = "Zou verwijderen" if dry_run else "Verwijderd"
        self.stdout.write(f"{verb}: {count} bronbestand(en) ouder dan {RETENTION_DAYS} dagen.")
        logger.info(
            "purge_recipe_import_files_done",
            extra={"removed": count, "dry_run": dry_run},
        )
