"""Plan de doorgeefmail twee dagen na het ophalen van een cadeaubroodje.

Dagelijkse cron (scripts/crontab), zelfde patroon als ``send_review_requests``:
selectie in ``forward_candidates`` (laag 1), per recht opnieuw getoetst onder
een lock in ``schedule_forward_mail`` (laag 2). Idempotent: een tweede run op
dezelfde dag plant niets. Zie gifts/services/forward_mail.py.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from core.utils import get_non_demo_tenants
from gifts.services.forward_mail import forward_candidates, schedule_forward_mail

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Plan de doorgeefmail voor cadeaubroodjes die 2+ dagen geleden zijn opgehaald."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon welke cadeaurechten een doorgeefmail zouden krijgen, zonder te plannen.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: geen gebruikersactie - dagelijkse cron; plannen gebeurt in schedule_forward_mail.
        dry_run: bool = options["dry_run"]
        today = timezone.localdate()
        planned = 0
        for tenant in get_non_demo_tenants():
            grant_ids = list(forward_candidates(tenant, today).values_list("pk", flat=True))
            for grant_id in grant_ids:
                if dry_run:
                    self.stdout.write(f"[DRY RUN] Doorgeefmail voor cadeaurecht {grant_id}")
                    continue
                try:
                    if schedule_forward_mail(tenant, grant_id, today=today):
                        planned += 1
                except Exception:
                    # Eén kapot recht mag de rest van de run niet stoppen.
                    logger.exception(
                        "gift_forward_schedule_failed", tenant_id=tenant.pk, grant_id=grant_id
                    )
        self.stdout.write(self.style.SUCCESS(f"Doorgeefmails gepland: {planned}"))
