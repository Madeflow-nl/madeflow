"""Management command: verklaar een boekingsregel met de hand (ADR-0021 regel 4).

Voor MadeFlow-beheer; geen scherm. Twee verklaringen voor één dagomzet of correctie:
``--aangekomen --kenmerk X`` (staat in de administratie) of ``--opnieuw`` (staat daar niet,
opnieuw versturen). De naam van wie het verklaart is verplicht en komt in de pogingentabel.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.exceptions import AccountingSyncError
from core.models import Tenant


class Command(BaseCommand):
    help = "Verklaar een boekingsregel: aangekomen met kenmerk, of opnieuw versturen"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij")
        parser.add_argument("--dagomzet", type=int, required=True, help="Id van de dagomzet-rij")
        parser.add_argument("--naam", type=str, required=True, help="Wie dit verklaart")
        kind = parser.add_mutually_exclusive_group(required=True)
        kind.add_argument("--aangekomen", action="store_true", help="Staat in de administratie")
        kind.add_argument("--opnieuw", action="store_true", help="Staat daar niet; opnieuw sturen")
        parser.add_argument("--kenmerk", type=str, default="", help="Kenmerk van het pakket")

    def handle(self, *args: Any, **options: Any) -> None:
        from orders.services.accounting_delivery_declare import declare_arrived, declare_resend

        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        source, name = options["dagomzet"], options["naam"]
        try:
            if options["aangekomen"]:
                declare_arrived(tenant, source, reference=options["kenmerk"], name=name)
                text = f"aangekomen met kenmerk {options['kenmerk'].strip()}"
            else:
                declare_resend(tenant, source, name=name)
                text = "opnieuw versturen; de volgende nachtrun probeert het"
        except AccountingSyncError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(f"{tenant.slug}: dagomzet {source} verklaard: {text}")
