"""Management command: de ochtendstand van elke SnelStart-koppeling, als JSON.

Alleen lezen, geen aanroep naar SnelStart. Voor de ochtendronde van de beveiligingsmelding
(``deploy/beveiligingsmelding/lees.sh dag``): zo ziet de eigenaar elke ochtend of de proefdag en
de nachtrun van gisteren goed gingen, ook tijdens de certificering (4 dec 2026).

Per actieve SnelStart-koppeling: de aanroepen en fouten van gisteren, de foutmelding op de
koppeling, wat niet aankwam (boekingsregels, facturen, ontvangsten) en de eindtoets van deze maand.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

NOT_ARRIVED = ("failed", "refused", "unknown")
RECENT_DAYS = 40


def _not_arrived_entries(tenant_id: int) -> int:
    from orders.models import AccountingEntry
    from orders.services.accounting_delivery_state import entry_state

    since = timezone.now() - timedelta(days=RECENT_DAYS)
    entries = AccountingEntry.objects.filter(
        tenant_id=tenant_id, created_at__gte=since
    ).prefetch_related("deliveries")
    return sum(1 for entry in entries if entry_state(entry) in NOT_ARRIVED)


def _month_check(tenant_id: int) -> str:
    from orders.models import AccountingDriftFinding

    start = timezone.localdate().replace(day=1)
    finding = (
        AccountingDriftFinding.objects.filter(
            tenant_id=tenant_id, record_type="snelstart_month", record_date=start
        )
        .order_by("-checked_at")
        .first()
    )
    return finding.status if finding else ""


def snapshot(config: Any) -> dict[str, Any]:
    """De stand van één koppeling; alleen tellingen, geen klantgegevens."""
    from orders.models import FAILED_SYNC_STATUSES, Invoice
    from orders.services.providers import snelstart_calls

    tenant_id = config.tenant_id
    yesterday = timezone.localdate() - timedelta(days=1)
    invoices = Invoice.objects.filter(tenant_id=tenant_id)
    return {
        "bakkerij": config.tenant.slug,
        "dag": yesterday.isoformat(),
        "aanroepen": snelstart_calls.day_counts(tenant_id, yesterday),
        "koppelfout": bool(config.last_error),
        "niet_aangekomen": _not_arrived_entries(tenant_id),
        "facturen_mislukt": invoices.filter(
            accounting_sync_status__in=FAILED_SYNC_STATUSES
        ).count(),
        "ontvangsten_mislukt": invoices.filter(
            accounting_payment_status__in=FAILED_SYNC_STATUSES
        ).count(),
        "eindtoets": _month_check(tenant_id),
    }


class Command(BaseCommand):
    help = "Ochtendstand van elke SnelStart-koppeling als JSON (alleen lezen)"

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.models import AccountingConfig

        configs = AccountingConfig.objects.filter(
            provider="snelstart", is_active=True
        ).select_related("tenant")
        self.stdout.write(json.dumps([snapshot(config) for config in configs]))
