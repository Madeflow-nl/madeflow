"""Rolt expired pending-modifications terug (COMMIT_13).

Wordt elk uur door cron aangeroepen. Voor elke Order met
`pending_modification_expires_at < now`: verwerk eerst de echte Mollie-status via
`settle_expired_pending_modification` (betaald = toepassen, mislukt/verlopen =
terugdraaien, nog open = laten staan). Zo verdwijnt een betaling die net na de
timeout binnenkwam niet meer (BakteamROOD okt 2026).

Productie-cron-regel staat in `scripts/crontab`.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.logging import get_logger
from orders.models import Order

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Rolt pending-modifications terug die hun expires_at-deadline gepasseerd zijn."

    def handle(self, *args: Any, **options: Any) -> None:
        from payments.services_modification import settle_expired_pending_modification

        now = timezone.now()
        expired = Order.objects.filter(
            pending_payment_id__isnull=False,
            pending_modification_expires_at__lt=now,
        )
        count = 0
        for order in expired.iterator():
            settle_expired_pending_modification(order)
            count += 1
        self.stdout.write(f"Settled {count} expired pending modification(s).")
        logger.info("cleanup_expired_pending_modifications_done", extra={"settled": count})
