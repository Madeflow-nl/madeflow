"""Management command: nachtelijke boekhouding-drift-controle (read-only).

Leest per gekoppelde tenant de gesyncte dagomzet-boekingen terug uit de
boekhouding en meldt drift via een bakker-alert (de bel) en de operator-digest.
Schrijft nooit naar de boekhouding. Zie ``docs/features/reconciliatie.md``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.models import Tenant

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Lees gesyncte boekingen terug uit de boekhouding en meld drift (read-only)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument(
            "--dry-run", action="store_true", help="Toon drift zonder alerts te schrijven"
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
                logger.exception("check_accounting_drift failed for tenant %s", tenant.slug)
                self.stderr.write(f"Error processing tenant {tenant.slug}")

    def _process_tenant(self, tenant: Tenant, dry_run: bool) -> None:
        from alerts.services import AlertService
        from orders.services.accounting_drift import (
            DEFAULT_MAX_CALLS,
            STATUS_AMOUNT_MISMATCH,
            STATUS_MISSING,
            STATUS_OK,
            STATUS_UNCHECKED,
            check_daily_revenue_drift,
            check_invoice_drift,
            estimate_drift_calls,
            persist_drift_findings,
            split_call_budget,
            summarize_drift_counts_from_findings,
            summarize_drift_for_alert,
        )
        from orders.services.accounting_sync import get_accounting_config

        config = get_accounting_config(tenant)
        if not config:
            return

        # Eindtoets (ADR-0014): btw-rapport en ongecategoriseerde omzet per maand. Draait
        # VÓÓR de drift-sweep: die gebruikt tot DEFAULT_MAX_CALLS van de Moneybird-limiet,
        # waarna de eindtoets een 429 kreeg en elke nacht "niet gecontroleerd" meldde
        # (prod-bevinding 1 okt 2026). De sweep rouleert en haalt een tekort later in.
        from django.utils import timezone

        from orders.services.accounting_vat_check import persist_vat_findings, run_vat_check

        vat_results = run_vat_check(config, timezone.localdate())
        for check in vat_results:
            self.stdout.write(f"{tenant.slug} {check.label}: {check.status} ({check.detail})")

        # Verdeel het plafond VOORAF over beide soorten: zonder die verdeling eet de
        # dagomzet het hele budget op en blijven facturen structureel ongecontroleerd
        # (prod-bevinding 26-07-2026). Verdeeld op verwachte calls, niet op records
        # (batch-soorten per portie van 100). Puur tellen, nul API-calls. De dagomzet krijgt
        # de rest van het plafond, niet precies zijn schatting: de schatting rekent geen
        # referentie-terugval, en zonder ruimte wordt een verdwenen externe factuur nooit
        # 'missing' (koude blik 1 okt 2026). Wat over blijft, gaat hieronder naar de facturen.
        n_dagomzet, n_facturen = estimate_drift_calls(config)
        _, budget_facturen = split_call_budget(n_dagomzet, n_facturen, DEFAULT_MAX_CALLS)
        budget_dagomzet = DEFAULT_MAX_CALLS - budget_facturen

        dagomzet = check_daily_revenue_drift(config, max_calls=budget_dagomzet)
        if not dagomzet.supported or dagomzet.skipped:
            self.stdout.write(f"{tenant.slug}: {dagomzet.skip_reason}")
            return

        # Ongebruikt dagomzet-budget vloeit terug naar de facturen; wat de dagomzet
        # meer verbruikte dan begroot gaat er wel af (nooit onder nul).
        rest = max(0, budget_dagomzet - dagomzet.api_calls)
        invoice = check_invoice_drift(config, max_calls=budget_facturen + rest)

        for kind, result in (("dagomzet", dagomzet), ("factuur", invoice)):
            summary = (
                f"{tenant.slug} {kind}: {result.count(STATUS_OK)} ok, "
                f"{result.count(STATUS_AMOUNT_MISMATCH)} afwijkend, "
                f"{result.count(STATUS_MISSING)} verdwenen, "
                f"{result.count(STATUS_UNCHECKED)} niet-gecheckt "
                f"({result.batch_calls} batch, {result.api_calls - result.batch_calls} los)"
            )
            if result.unchecked_over_cap:
                summary += f"; plafond bereikt, {result.unchecked_over_cap} niet gecheckt"
            self.stdout.write(summary)

        if dry_run:
            # Preview blijft read-only: niets persisteren, geen acks meewegen.
            problem_count, _ = summarize_drift_for_alert(dagomzet, invoice)
            # Eindtoets telt zoals de echte run: afwijking, memoriaal en niet gecontroleerd.
            vat_problems = (STATUS_AMOUNT_MISMATCH, STATUS_MISSING, STATUS_UNCHECKED)
            problem_count += sum(1 for c in vat_results if c.status in vat_problems)
            if problem_count:
                self.stdout.write(
                    f"[DRY-RUN] {tenant.slug}: zou alert zetten ({problem_count} probleem(en))"
                )
            return

        # Persisteer de findings en tel ack-bewust uit de opslag: een verklaarde,
        # onveranderde afwijking meldt niet meer; een gewijzigd bedrag of 'missing' wel.
        persist_drift_findings(tenant, daily_revenue=dagomzet, invoice=invoice)
        persist_vat_findings(tenant, vat_results)
        alert_summary = summarize_drift_counts_from_findings(tenant)
        AlertService.create_or_update_accounting_drift_alert(
            tenant,
            problem_count=alert_summary.deviating + alert_summary.unchecked,
            unchecked_count=alert_summary.unchecked,
            message=alert_summary.message,
        )
