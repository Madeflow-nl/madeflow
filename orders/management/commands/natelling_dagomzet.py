"""Management command: tel de geboekte dagomzet na uit de bestelregels.

Alleen lezen: drukt per omzetdag en btw-tarief de verschillen af, plus de
bestellingen die aan een dagomzet hangen maar er niet horen. Meldt niets en
wijzigt niets. Zie docs/features/boekingenlijst.md en ADR-0021, regel 6.
"""

# audit: geen gebruikersactie - controle die alleen leest

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from core.models import Tenant


class Command(BaseCommand):
    help = "Tel de dagomzet na uit de bestelregels (alleen lezen)"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument("--vanaf", type=date.fromisoformat, help="Eerste omzetdag (JJJJ-MM-DD)")
        parser.add_argument("--tot", type=date.fromisoformat, help="Laatste omzetdag (JJJJ-MM-DD)")
        parser.add_argument(
            "--ook-oude-rekenwijze",
            action="store_true",
            help="Tel ook rijen van voor de huidige rekenwijze mee (ter informatie)",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.accounting_recount import recount

        tenants = Tenant.objects.filter(is_demo=False).order_by("slug")
        if options.get("tenant"):
            tenants = tenants.filter(slug=options["tenant"])

        for tenant in tenants:
            result = recount(
                tenant,
                options.get("vanaf"),
                options.get("tot"),
                include_legacy=options["ook_oude_rekenwijze"],
            )
            misplaced = list(result.misplaced.values_list("pk", "status", "daily_revenue__date"))
            self.stdout.write(
                f"{tenant.slug}: {result.days} dagen, {len(result.differences)} verschillen, "
                f"{len(misplaced)} hangt waar hij niet hoort"
            )
            for diff in result.differences:
                self.stdout.write(
                    f"  {diff.day} {(diff.rate * 100).normalize():f}%: geboekt {diff.booked}, "
                    f"bestelregels {diff.from_orders}, verschil {diff.delta}"
                )
            for pk, status, day in misplaced:
                self.stdout.write(f"  bestelling {pk} ({status}) hangt aan de dagomzet van {day}")
