"""Ruim nooit-hervatte kassa-kladjes (held carts) van vóór vandaag op.

Een opgeslagen tafel (`HeldCart`) die nooit is teruggeladen blijft anders eindeloos
hangen. Deze nachtelijke opschoning (via ``run_cron``) verwijdert per tenant de
kladjes met een ``created_at`` van vóór vandaag; kladjes van vandaag blijven staan.
Idempotent en tenant-gescoopt (``for_tenant``). ``--dry-run`` toont alleen.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger
from kassa.models import HeldCart

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Verwijder opgeslagen kassa-tafels (held carts) van vóór vandaag."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon welke tafels verwijderd zouden worden, zonder te verwijderen.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        vandaag = timezone.localdate()

        from core.utils import get_non_demo_tenants

        totaal = 0
        for tenant in get_non_demo_tenants():
            oude = HeldCart.objects.for_tenant(tenant).filter(created_at__date__lt=vandaag)
            count = oude.count()
            if count == 0:
                continue
            totaal += count
            if dry_run:
                self.stdout.write(
                    f"[DRY RUN] [{tenant.name}] {count} oude tafel(s) zouden worden verwijderd."
                )
                continue
            oude.delete()
            self.stdout.write(f"[{tenant.name}] {count} oude tafel(s) verwijderd.")

        logger.info("held_carts_opgeschoond", total=totaal, dry_run=dry_run)
