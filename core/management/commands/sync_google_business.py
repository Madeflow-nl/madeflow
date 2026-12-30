"""Dagelijkse vangnet-sync van openingstijden naar Google Business Profile.

Loopt over alle tenants met een actieve GoogleBusinessConfig en roept
`sync_tenant`. De inline-trigger (bij het opslaan van een locatie) dekt de meeste
gevallen; deze cron vangt wijzigingen op die de trigger misten (bv. een tijdelijke
Google-storing). Diff-bewust: ongewijzigde tenants kosten geen PATCH.

INFRA: draait 1x/dag via scripts/crontab. Test dit command op de server (dry-run)
voordat erop geleund wordt; het wordt pas actief als de cron-container de nieuwe
crontab oppakt bij deploy.
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

logger = logging.getLogger(__name__)

THROTTLE_SECONDS = 1.0  # kleine pauze tussen tenants i.v.m. Google-quota
MIN_SYNC_INTERVAL = timedelta(hours=6)  # respecteer last_sync_at: skip recent gesynct


class Command(BaseCommand):
    help = "Sync reguliere openingstijden van alle actieve Google-koppelingen (vangnet-cron)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Negeer de last_sync_at-guard en sync elke actieve config.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from core.models import GoogleBusinessConfig
        from core.services.google_business_sync import sync_tenant

        force: bool = options.get("force", False)
        cutoff = timezone.now() - MIN_SYNC_INTERVAL

        configs = GoogleBusinessConfig.objects.filter(is_active=True).select_related("tenant")
        synced = 0
        skipped = 0
        for config in configs:
            if not force and config.last_sync_at and config.last_sync_at > cutoff:
                skipped += 1
                continue
            try:
                sync_tenant(config)
                synced += 1
            except Exception:
                logger.exception("google_cron_sync_failed", extra={"tenant": config.tenant_id})
            time.sleep(THROTTLE_SECONDS)

        self.stdout.write(
            f"Google sync klaar: {synced} gesynct, {skipped} overgeslagen (recent gesynct)."
        )
