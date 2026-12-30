"""Tel de klanten die op deze installatie echt live draaien.

Gebruikt door ``scripts/deploy_klanten_remote.sh``: zolang er op customers geen enkele klant
live is, hoeft een release niet de wachttijd na canary af te wachten. Live = actief, geen
demo en ``live_sinds`` ingevuld. Uitvoer: één regel ``LIVE=<aantal>``, daarna de slugs.
Zie docs/runbooks/customers-server.md.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand


def live_klanten() -> list[str]:
    """Slugs van actieve, echte klanten met een livedatum."""
    from core.models import Tenant

    return list(
        Tenant.objects.filter(is_active=True, is_demo=False, live_sinds__isnull=False)
        .order_by("slug")
        .values_list("slug", flat=True)
    )


class Command(BaseCommand):
    help = "Tel de klanten die live draaien (voor de wachttijd van deploy-klanten)."

    def handle(self, *args: Any, **options: Any) -> None:
        slugs = live_klanten()
        self.stdout.write(f"LIVE={len(slugs)}")
        for slug in slugs:
            self.stdout.write(slug)
