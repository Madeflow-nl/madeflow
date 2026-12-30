"""Management command: bind een Exact-koppeling toch aan een andere administratie.

Voor MadeFlow-beheer; geen scherm. Het scherm weigert een andere administratie zodra er een
verzendpoging bestaat (ADR-0021 regel 4). Dit commando doet het toch, voor als bij het koppelen
de verkeerde is gekozen. De inrichting wordt gewist. Wat al naar de oude administratie ging
staat daarna in de nachtelijke melding tot het is verklaard met ``boeking_verklaren``.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.exceptions import AccountingSyncError
from core.models import Tenant


class Command(BaseCommand):
    help = "Bind de Exact-koppeling van een bakkerij aan een andere administratie"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument("--administratie", type=str, required=True, help="Code in Exact")
        parser.add_argument("--naam", type=str, required=True, help="Wie dit doet")

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.models import AccountingConfig
        from orders.services.accounting_delivery_state import moved_sources
        from orders.services.exact_connect import force_division

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        config = AccountingConfig.objects.filter(tenant=tenant, provider="exact").first()
        if config is None:
            raise CommandError("Deze bakkerij heeft geen koppeling met Exact Online.")
        code = options["administratie"]
        try:
            force_division(config, code, name=options["naam"])
        except AccountingSyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{tenant.slug}: gebonden aan administratie {code}; richt opnieuw in.")
        moved = moved_sources(tenant.pk, "exact", code, "")
        if moved:
            self.stdout.write(
                f"{len(moved)} dagomzet(ten) hebben een poging naar de oude administratie en "
                f"staan in de melding tot ze zijn verklaard: {', '.join(map(str, moved))}"
            )
