"""Management command: tel bestellingen en facturen zonder plek in de boekhouding.

Alleen lezen. Schrijft de tellingen uit ``accounting_home_check`` naar stdout en
wijzigt, boekt of meldt niets. Bedoeld als nulmeting vóór en na elke reparatie uit
docs/plans/PLAN_BOEKING_GATEN.md.
"""

# audit: geen gebruikersactie - leescommando, wijzigt niets

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant

MAX_DETAILS = 50


class Command(BaseCommand):
    help = "Tel bestellingen en facturen zonder plek in de boekhouding (alleen lezen)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument("--vanaf", type=str, help="Tel vanaf deze datum (JJJJ-MM-DD)")
        parser.add_argument("--details", action="store_true", help="Toon de rijen per telling")

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.accounting_home_check import findings

        since = self._since(options.get("vanaf"))
        tenants = Tenant.objects.filter(is_demo=False)
        if options.get("tenant"):
            tenants = tenants.filter(slug=options["tenant"])

        for tenant in tenants:
            self.stdout.write(f"{tenant.slug}:")
            for finding in findings(tenant, since):
                self.stdout.write(
                    f"  {finding.key}: {finding.count()} ({finding.total()}) - {finding.label}"
                )
                if options["details"]:
                    for row in finding.rows[:MAX_DETAILS]:
                        self.stdout.write(f"    {row}")

    @staticmethod
    def _since(value: str | None) -> date | None:
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError as e:
            raise CommandError("--vanaf verwacht een datum als JJJJ-MM-DD") from e
