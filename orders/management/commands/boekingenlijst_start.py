"""Management command: zet de ingangsdatum van de boekingenlijst voor één bakkerij.

Voor MadeFlow-beheer, bij de livegang van de lijst. Vanaf die boekdatum krijgt elke
dagomzet en correctie een regel. Weigert zodra er een regel bestaat. Zie ADR-0021, regel 3.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant


class Command(BaseCommand):
    help = "Zet de ingangsdatum van de boekingenlijst voor een bakkerij"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument(
            "--vanaf", type=date.fromisoformat, required=True, help="Ingangsdatum (JJJJ-MM-DD)"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.accounting_entries import ListStartRefused, start_list

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        try:
            config = start_list(tenant, options["vanaf"])
        except ListStartRefused as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{tenant.slug}: boekingenlijst vanaf {config.list_from}")
