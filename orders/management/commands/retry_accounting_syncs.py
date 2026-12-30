"""Retry failed accounting syncs for all active tenants.

Run nightly at 22:00 via cron. Only retries status=failed, not failed_permanent.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from core.logging import get_logger
from orders.models import AccountingConfig
from orders.services.accounting_catch_up import sync_waiting
from orders.services.accounting_sync import retry_failed_syncs

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Retry failed accounting syncs voor alle actieve tenants"

    def handle(self, **options: object) -> None:
        active_configs = AccountingConfig.objects.filter(is_active=True).select_related("tenant")

        total_retried = 0
        total_succeeded = 0
        total_failed = 0

        for config in active_configs:
            tenant = config.tenant
            if not tenant.accounting_enabled:
                continue

            stats = retry_failed_syncs(tenant)
            # Pakketten met een inrichtkaart: ook wat op de inrichting wachtte komt nu mee.
            waiting = sync_waiting(tenant)
            if waiting["offered"]:
                self.stdout.write(
                    f"  {tenant.name}: {waiting['offered']} wachtende boekingen aangeboden, "
                    f"{waiting['remaining']} volgen"
                )

            if stats["retried"] > 0:
                logger.info(
                    "accounting_retry_tenant",
                    extra={
                        "tenant": tenant.name,
                        "retried": stats["retried"],
                        "succeeded": stats["succeeded"],
                        "failed": stats["failed"],
                    },
                )
                self.stdout.write(
                    f"  {tenant.name}: {stats['retried']} retried, "
                    f"{stats['succeeded']} succeeded, {stats['failed']} failed"
                )

            total_retried += stats["retried"]
            total_succeeded += stats["succeeded"]
            total_failed += stats["failed"]

            # Update alert after retry
            from alerts.services import AlertService

            AlertService.create_or_update_sync_alert(tenant)

        self.stdout.write(
            self.style.SUCCESS(
                f"Done: {total_retried} retried, {total_succeeded} succeeded, {total_failed} failed"
            )
        )
