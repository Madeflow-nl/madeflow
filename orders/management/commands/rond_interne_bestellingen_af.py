"""Rond interne bestellingen (eigen verkooppunten) na de afhaaldag af.

Zie ``orders.services.interne_bestelling.rond_interne_bestellingen_af`` en
docs/features/eigen-verkooppunten.md.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from orders.services.interne_bestelling import rond_interne_bestellingen_af


class Command(BaseCommand):
    help = "Rond interne bestellingen voor eigen verkooppunten na de afhaaldag af."

    def handle(self, *args: Any, **options: Any) -> None:
        from core.utils import get_non_demo_tenants

        vandaag = timezone.localdate()
        totaal = 0
        for tenant in get_non_demo_tenants():
            totaal += rond_interne_bestellingen_af(tenant, vandaag)
        self.stdout.write(f"{totaal} interne bestelling(en) afgerond.")
