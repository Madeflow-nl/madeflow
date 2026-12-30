"""Vaste controle na de verzamelfactuur-run (cron 06:35 UTC, run start 06:05).

Vangt ook het geval dat de wrapper zelf niet meer aan zijn melding toekwam (bijvoorbeeld
de hele container weg). Een afgemaakte run laat geen klant met een factuurdatum van vandaag
of eerder achter; zie ``orders.services.factuurrun_bewaking``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from orders.services.factuurrun_bewaking import meld_achterstand


class Command(BaseCommand):
    help = "Meld als de factuurrun van vandaag klanten of facturen liet liggen."

    def handle(self, *args: Any, **options: Any) -> None:
        gevonden = meld_achterstand("De factuurrun van vanochtend is niet afgemaakt.")
        for a in gevonden:
            self.stdout.write(
                f"FACTUURRUN_ACHTERSTAND: tenant={a.tenant_slug} "
                f"klanten={len(a.klanten)} facturen={','.join(a.facturen) or '-'}"
            )
        self.stdout.write(f"CONTROLEER_FACTUURRUN: tenants_met_achterstand={len(gevonden)}")
