"""Maak het nachtelijke anker van het agent-logboek per tenant (ADR-0019, 00:00 in de crontab,
vlak voor de platform-digest van 00:05 die het controlegetal meeneemt)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from api.services.agent_anker import betrokken_tenants, maak_anker


class Command(BaseCommand):
    help = "Leg per tenant het laatste volgnummer en de hash van het agent-logboek vast."

    def handle(self, *args: Any, **options: Any) -> None:
        for tenant in betrokken_tenants():
            anker = maak_anker(tenant)
            self.stdout.write(f"{tenant.slug}: anker {anker.datum} regel {anker.volgnummer}")
