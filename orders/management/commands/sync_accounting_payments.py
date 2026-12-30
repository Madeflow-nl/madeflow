"""Registreer pending betalingen van facturen in de boekhouding.

Draait frequent (kwartier-cadans) via cron. Per actieve koppeling met een pakket dat
betalingen registreert (Moneybird, en Exact per ontvangst sinds COMMIT_12b) worden de
`pending` facturen met een gevuld `accounting_external_id` doorgezet via
`sync_invoice_payment`. Idempotent: een al `synced` factuur wordt overgeslagen.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from core.logging import get_logger
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_payment_sync import books_invoice_payments, sync_invoice_payment

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Registreer pending betalingen van facturen in de boekhouding"

    def handle(self, **options: object) -> None:
        active_configs = [
            config
            for config in AccountingConfig.objects.filter(is_active=True).select_related("tenant")
            if books_invoice_payments(config)
        ]

        total_processed = 0
        total_synced = 0
        total_failed = 0

        for config in active_configs:
            tenant = config.tenant
            if not tenant.accounting_enabled:
                continue

            pending = Invoice.objects.filter(
                tenant=tenant, accounting_payment_status="pending"
            ).exclude(accounting_external_id="")

            for invoice in pending:
                total_processed += 1
                sync_invoice_payment(invoice)
                invoice.refresh_from_db(fields=["accounting_payment_status"])
                if invoice.accounting_payment_status == "synced":
                    total_synced += 1
                elif invoice.accounting_payment_status in ("failed", "failed_permanent"):
                    total_failed += 1

            # Melding bijwerken op basis van de actuele failed-stand.
            from alerts.services import AlertService

            AlertService.create_or_update_payment_alert(tenant)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done: {total_processed} processed, {total_synced} synced, "
                f"{total_failed} failed"
            )
        )
