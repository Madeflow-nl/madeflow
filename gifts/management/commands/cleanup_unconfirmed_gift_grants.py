"""Ruim onbevestigde cadeau-aanmeldingen op die ouder zijn dan 24 uur.

Dagelijkse cron (scripts/crontab). Zie gifts/services/unconfirmed_cleanup.py.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.logging import get_logger
from core.utils import get_non_demo_tenants
from gifts.services.unconfirmed_cleanup import delete_stale_unconfirmed_grants

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Verwijder cadeau-aanmeldingen die na 24 uur nog niet bevestigd zijn."

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: geen gebruikersactie - dagelijkse cron; zie delete_stale_unconfirmed_grants.
        now = timezone.now()
        total = 0
        for tenant in get_non_demo_tenants():
            total += delete_stale_unconfirmed_grants(tenant, now)
        logger.info("gift_unconfirmed_cleanup", deleted=total)
        self.stdout.write(f"{total} onbevestigde cadeau-aanmeldingen verwijderd")
