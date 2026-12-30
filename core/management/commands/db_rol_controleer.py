"""Meld het als de app als database-superuser verbindt (ADR-0019 Regel 7).

``entrypoint.prod.sh`` draait dit bij elke start. Zonder ``--streng`` alleen een waarschuwing
(exit 0), zodat de app blijft starten tot de rol is uitgerold; met ``--streng`` exit 1.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import connection

from core.services.db_rol import huidige_rol


class Command(BaseCommand):
    help = "Controleer dat de app niet als database-superuser verbindt."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--streng", action="store_true", help="Exit 1 bij een onveilige rol.")

    def handle(self, *args: Any, **options: Any) -> None:
        if connection.vendor != "postgresql":
            self.stdout.write("Geen PostgreSQL: overgeslagen.")
            return
        with connection.cursor() as cursor:
            status = huidige_rol(cursor)
        if status.veilig:
            self.stdout.write(f"Databaserol {status.rol}: geen superuser. Goed.")
            return
        melding = (
            f"WAARSCHUWING: de app verbindt als {status.rol} met superuser of rolbeheer; "
            "zet DATABASE_URL op de app-rol (docs/features/agent-ingang.md, runbook databaserol)."
        )
        if options["streng"]:
            raise CommandError(melding)
        self.stderr.write(melding)
