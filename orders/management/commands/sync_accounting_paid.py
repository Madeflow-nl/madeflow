"""Betaald per bank: zet facturen die in het boekhoudpakket zijn afgeletterd op betaald (COMMIT_15).

Draait 's nachts, buiten het onderhoudsvenster van Exact (04:00 tot 04:30). Per actieve
koppeling waarvan het pakket dit kan (``Capabilities.open_invoices``). Een fout bij één bakkerij
stopt de rest niet; bij die bakkerij wijzigt dan niets en de volgende nacht probeert hij opnieuw.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from core.logging import get_logger
from orders.models import AccountingConfig
from orders.services.accounting_paid_sync import mark_paid_from_accounting
from orders.services.providers import exact_client
from orders.services.providers.registry import provider_for, uses_contract

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Zet facturen die in het boekhoudpakket betaald zijn op betaald"

    def handle(self, **options: object) -> None:
        if exact_client.in_maintenance_window():
            self.stdout.write("Onderhoudsvenster van Exact (04:00-04:30): niets gedaan.")
            return
        marked = 0
        for config in AccountingConfig.objects.filter(is_active=True).select_related("tenant"):
            if not config.tenant.accounting_enabled or not uses_contract(config.provider):
                continue
            provider = provider_for(config)
            if not provider.capabilities.open_invoices:
                continue
            try:
                result = mark_paid_from_accounting(config, provider)
            except Exception:
                logger.exception(
                    "sync_accounting_paid_failed", extra={"tenant": config.tenant.slug}
                )
                continue
            marked += len(result.marked)
        self.stdout.write(self.style.SUCCESS(f"Done: {marked} facturen op betaald"))
