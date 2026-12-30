"""Management command: nachtelijke Mollie-payout-sync (Blok B, read-only).

Loopt de gekoppelde tenants langs en spiegelt hun Mollie-uitbetalingen lokaal in
``MolliePayout``. Eigen command (los van de drift-check) zodat falen van het ene
het andere niet meesleept. Read-only richting Mollie. Zie
``docs/features/reconciliatie.md``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Haal Mollie-uitbetalingen op en spiegel ze lokaal (read-only)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Ophalen en tonen zonder lokaal weg te schrijven",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenant_slug: str | None = options.get("tenant")

        tenants = Tenant.objects.filter(is_demo=False)
        if tenant_slug:
            tenants = tenants.filter(slug=tenant_slug)

        for tenant in tenants:
            try:
                self._process_tenant(tenant, dry_run)
            except Exception:
                # Isoleer per tenant: een fout bij A mag de run voor B niet stoppen.
                logger.exception("sync_mollie_payouts failed for tenant %s", tenant.slug)
                self.stderr.write(f"Error processing tenant {tenant.slug}")

    def _process_tenant(self, tenant: Tenant, dry_run: bool) -> None:
        from payments.payout_classify import classify_payouts_for_tenant
        from payments.payout_sync import sync_payouts_for_tenant

        result = sync_payouts_for_tenant(tenant, dry_run=dry_run)
        if result.skipped:
            self.stdout.write(f"{tenant.slug}: {result.skip_reason}")
            return
        prefix = "[DRY-RUN] " if dry_run else ""
        line = (
            f"{prefix}{tenant.slug}: {result.synced} settlements, "
            f"{result.unmatched_payments} betalingen buiten MadeFlow-periode "
            f"({result.api_calls} API-calls)"
        )
        if not dry_run:
            # Eén run, één schrijver: classificeer direct na het ophalen.
            summary = classify_payouts_for_tenant(tenant)
            line += (
                f"; aansluiting: {summary.sluit} sluit, "
                f"{summary.bijzonderheden} bijzonderheden, {summary.onverklaard} onverklaard"
            )
        self.stdout.write(line)
