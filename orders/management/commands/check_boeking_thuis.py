"""Management command: meld bestellingen en facturen zonder plek in de boekhouding.

Draait elke nacht na de dagomzet. Per bakkerij: tellen en de melding zetten of
sluiten. Een fout bij de ene bakkerij stopt de andere niet en geeft een eigen
melding. Zie docs/features/afrekenkeuze-bij-afronden.md.
"""

# audit: geen gebruikersactie - nachtelijke controle

from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.utils import timezone

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Meld bestellingen en facturen die in geen dagomzet en op geen factuur staan"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument(
            "--dry-run", action="store_true", help="Toon de telling zonder melding te schrijven"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.accounting_home_alert import report_check_failed, report_home_findings
        from orders.services.accounting_home_check import dagomzet_vandaag, due_findings

        # Niet timezone.localdate(): om 23:20 UTC is het in de winter al morgen.
        today = dagomzet_vandaag()
        tenants = Tenant.objects.filter(is_demo=False)
        if options.get("tenant"):
            tenants = tenants.filter(slug=options["tenant"])

        for tenant in tenants:
            try:
                if options["dry_run"]:
                    count = sum(f.count() for f in due_findings(tenant, today))
                else:
                    count, _amount = report_home_findings(tenant, today)
                self.stdout.write(f"{tenant.slug}: {count} zonder boeking")
            except Exception:
                # Per bakkerij geïsoleerd, en nooit stil: de fout krijgt een eigen melding.
                logger.exception("check_boeking_thuis failed for tenant %s", tenant.slug)
                self.stderr.write(f"Error processing tenant {tenant.slug}")
                if not options["dry_run"]:
                    report_check_failed(tenant)

        self._check_list_chain(timezone.now(), options["dry_run"], options.get("tenant"))

    def _check_list_chain(self, today_now: Any, dry_run: bool, slug: str | None) -> None:
        """Bewaak de nachtketen van de boekingenlijst: een oude stempel gaat naar beheer."""
        from orders.services.accounting_list_report import report_stale_chains, stale_chains

        if dry_run:
            stale = [config.tenant.slug for config in stale_chains(today_now, slug)]
        else:
            stale = report_stale_chains(today_now, slug)
        if stale:
            self.stdout.write(f"boekingenlijst: keten niet afgemaakt bij {', '.join(stale)}")
