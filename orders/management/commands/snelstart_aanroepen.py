"""Management command: aanroepen naar SnelStart per dag, met het foutpercentage.

Alleen lezen. Voor de certificering: SnelStart kijkt twee weken naar het aantal aanroepen en
het percentage dat misgaat. Zie ``orders/services/providers/snelstart_calls.py``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant


class Command(BaseCommand):
    help = "Toon per dag de aanroepen naar SnelStart en het foutpercentage"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument("--dagen", type=int, default=14, help="Aantal dagen terug (max 40)")

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.providers import snelstart_calls

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        days = max(1, min(int(options["dagen"]), 40))
        total = errors = 0
        for day, counts in snelstart_calls.history(tenant.pk, days):
            total, errors = total + counts["total"], errors + counts["errors"]
            share = counts["errors"] * 100 / counts["total"] if counts["total"] else 0
            self.stdout.write(
                f"{day.isoformat()}  {counts['total']:5d} aanroepen  {counts['errors']:4d} fout "
                f"({share:5.1f}%)  {counts['rate_limited']:3d} limiet"
            )
        share = errors * 100 / total if total else 0
        self.stdout.write(f"Totaal {days} dagen: {total} aanroepen, {errors} fout ({share:.1f}%).")
