"""Verwijdert agent-oproeplog en ruwe IP-adressen ouder dan 180 dagen (ADR-0018/0019 Regel 6).

Het logboek zelf blijft staan (alleen ``ip_hash``, de keten breekt niet); alleen de losse
``AgentLogboekIP``-rijen met het ruwe adres gaan weg, zoals de privacy-afspraak belooft.

Platform-brede onderhoudscron over alle tenants; batchgewijs, geen ``log_activity``.
Nachtelijke regel in ``scripts/crontab`` en ``deploy/zelf/crontab``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.models import AgentCallLog, AgentLogboekIP

BEWAARTERMIJN_DAGEN = 180
BATCH = 1000


class Command(BaseCommand):
    help = "Verwijder agent-oproeplog en ruwe IP-adressen ouder dan 180 dagen."

    def handle(self, *args: Any, **options: Any) -> None:
        grens = timezone.now() - timedelta(days=BEWAARTERMIJN_DAGEN)
        verwijderd = 0
        while True:
            # tenant-unscoped: platform-brede bewaartermijn over alle tenants (cron)
            ids = list(
                AgentCallLog.objects.filter(tijd__lt=grens).values_list("pk", flat=True)[:BATCH]
            )
            if not ids:
                break
            # tenant-unscoped: platform-brede bewaartermijn over alle tenants (cron)
            AgentCallLog.objects.filter(pk__in=ids).delete()
            verwijderd += len(ids)
        # tenant-unscoped: platform-brede bewaartermijn over alle tenants (cron)
        ips, _ = AgentLogboekIP.objects.filter(tijd__lt=grens).delete()
        self.stdout.write(
            f"Verwijderd: {verwijderd} agent-oproepen en {ips} IP-adressen van voor {grens:%Y-%m-%d}."
        )
