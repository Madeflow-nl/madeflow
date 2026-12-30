"""Herinner en laat vervallen: vaste bestellingen van gasten die nog op de klik wachten.

Elk uur op :20, buiten de incasso-ronde van 06:00. De logica staat in
``recurring_orders/services/guest_activation_cron.py``; dit command loopt alleen de
bakkerijen af, vangt fouten per bakkerij en rapporteert.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.logging import get_logger

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Herinner en laat vervallen: vaste bestellingen van gasten die op activatie wachten."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Laat zien wat er zou gebeuren, zonder iets te wijzigen of te versturen.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: geen gebruikersactie - geplande taak; de services loggen elke mutatie.
        from core.utils import get_non_demo_tenants
        from recurring_orders.services.guest_activation_cron import process_guest_activations

        dry_run: bool = options["dry_run"]
        now = timezone.now()
        for tenant in get_non_demo_tenants():
            try:
                stats = process_guest_activations(tenant, now, dry_run=dry_run)
            except Exception:  # noqa: BLE001 - één bakkerij mag de ronde niet stoppen
                logger.exception("process_recurring_activations_tenant_failed", tenant_id=tenant.pk)
                continue
            if stats.reminded or stats.expired or stats.retry or stats.swept:
                prefix = "[DRY RUN] " if dry_run else ""
                self.stdout.write(
                    f"{prefix}[{tenant.name}] herinnerd {len(stats.reminded)}, vervallen "
                    f"{len(stats.expired)}, opnieuw proberen {len(stats.retry)}, "
                    f"opgeruimd {len(stats.swept)}"
                )
