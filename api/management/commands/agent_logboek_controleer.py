"""Controleer het agent-logboek tegen zijn ankers (ADR-0019, 04:00 in de crontab).

Exit 1 als bij een tenant de keten kapot is (na alarm en pauze), zodat cron het ook meldt.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from api.services.agent_anker import betrokken_tenants, controleer


class Command(BaseCommand):
    help = "Reken de keten van het agent-logboek na; alarm en pauze bij een breuk."

    def handle(self, *args: Any, **options: Any) -> None:
        kapot = []
        for tenant in betrokken_tenants():
            uitkomst = controleer(tenant)
            if uitkomst.gaaf:
                self.stdout.write(f"{tenant.slug}: logboek gaaf")
            else:
                kapot.append(f"{tenant.slug} vanaf regel {uitkomst.breuk_bij}")
        if kapot:
            raise CommandError("Logboek beschadigd: " + "; ".join(kapot))
