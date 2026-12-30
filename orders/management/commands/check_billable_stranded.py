"""Management command: signaleer factureerbare orders buiten de auto-facturatie.

Periodieke reconciliatie (read-only behalve de bel-alert): voor elke echte tenant
zet ``invoice_reconciliation`` ``billable()`` af tegen wat de cron kan oppakken en
meldt het verschil via een bakker-alert. Borgt de meta-les van het stille-omzetlek:
een order die nooit gefactureerd wordt, geeft nu een alarm. Zie het plan
PLAN_FACTURATIE_SINGLE_SOURCE_QUEUE.md.
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Signaleer factureerbare orders die buiten de automatische facturatie hangen"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument(
            "--dry-run", action="store_true", help="Toon de telling zonder alert te schrijven"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from alerts.services import AlertService
        from orders.services.invoice_reconciliation import count_stranded_billable

        dry_run: bool = options["dry_run"]
        tenant_slug: str | None = options.get("tenant")

        tenants = Tenant.objects.filter(is_demo=False)
        if tenant_slug:
            tenants = tenants.filter(slug=tenant_slug)

        for tenant in tenants:
            try:
                count = count_stranded_billable(tenant)
                self.stdout.write(f"{tenant.slug}: {count} gestrand")
                if dry_run:
                    continue
                AlertService.create_or_update_billable_stranded_alert(tenant, count=count)
            except Exception:
                # Isoleer per tenant: een fout bij A mag de run voor B niet stoppen.
                logger.exception("check_billable_stranded failed for tenant %s", tenant.slug)
                self.stderr.write(f"Error processing tenant {tenant.slug}")
