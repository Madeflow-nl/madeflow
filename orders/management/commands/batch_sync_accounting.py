"""Batch sync pending invoices based on per-tenant sync_frequency.

Run nightly at 22:00 via cron. Checks each tenant's configured frequency
(daily/weekly/monthly) and syncs pending invoices accordingly.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.logging import get_logger
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_sync import sync_invoice

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Batch sync pending invoices naar boekhoudpakket (dagelijks/wekelijks/maandelijks)"

    def handle(self, **options: object) -> None:
        today = timezone.localdate()
        total_synced = 0
        total_failed = 0

        active_configs = AccountingConfig.objects.filter(is_active=True).select_related("tenant")

        for config in active_configs:
            tenant = config.tenant
            if not tenant.accounting_enabled:
                continue

            freq = config.sync_frequency

            if freq == "daily":
                should_run = True
            elif freq == "weekly" and today.weekday() == 0:  # maandag
                should_run = True
            elif freq == "monthly" and today.day == 1:
                should_run = True
            else:
                # per_invoice doet het al direct, off doet niets
                continue

            if not should_run:
                continue

            pending = Invoice.objects.filter(
                tenant=tenant,
                accounting_sync_status="pending",
            )
            count = pending.count()
            if count == 0:
                continue

            synced = 0
            failed = 0
            for invoice in pending:
                sync_invoice(invoice)
                invoice.refresh_from_db(fields=["accounting_sync_status"])
                if invoice.accounting_sync_status == "synced":
                    synced += 1
                else:
                    failed += 1

            logger.info(
                "batch_sync_tenant",
                extra={
                    "tenant": tenant.name,
                    "frequency": freq,
                    "total": count,
                    "synced": synced,
                    "failed": failed,
                },
            )
            self.stdout.write(f"  {tenant.name} ({freq}): {synced} synced, {failed} failed")

            total_synced += synced
            total_failed += failed

        self.stdout.write(self.style.SUCCESS(f"Done: {total_synced} synced, {total_failed} failed"))
