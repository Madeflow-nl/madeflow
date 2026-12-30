"""Management command: verzet bij uitzondering de startdatum van een boekhoudkoppeling.

Voor MadeFlow-beheer. De startdatum en de ingangsdatum van de boekingenlijst liggen vast zodra
er een regel bestaat; het scherm weigert een andere datum. Dit commando zet beide toch, en
alleen samen. Geen scherm: zie ADR-0021, regel 3.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.exceptions import AccountingSyncError
from core.models import Tenant


class Command(BaseCommand):
    help = "Verzet de startdatum en de ingangsdatum van de boekingenlijst voor een bakkerij"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument(
            "--vanaf", type=date.fromisoformat, required=True, help="De 1e van een maand"
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.models import AccountingConfig
        from orders.services.accounting_scope import force_start_date

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        config = AccountingConfig.objects.filter(tenant=tenant).first()
        if config is None:
            raise CommandError("Deze bakkerij heeft geen boekhoudinstelling.")
        try:
            force_start_date(config, options["vanaf"])
        except AccountingSyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"{tenant.slug}: startdatum en ingangsdatum van de lijst staan op {config.books_from}"
        )
