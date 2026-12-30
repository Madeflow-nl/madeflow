"""Richt de app-databaserol in (ADR-0019 Regel 7).

Draait onder de eigenaarsrol, na ``migrate`` in ``entrypoint.prod.sh``:

    DATABASE_URL="$DATABASE_URL_EIGENAAR" DATABASE_URL_APP="<app-url>" \\
        python manage.py db_rol_inrichten

Rolnaam en wachtwoord komen uit ``DATABASE_URL_APP``; nooit uit de code. Staat
``DATABASE_URL_BACKUP`` er ook, dan wordt daarnaast de backup-rol (alleen lezen) ingericht. Exit 1 bij een fout
(fail-closed: dan start de app niet op een half ingerichte rol).
"""

from __future__ import annotations

import os
from typing import Any

import environ
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core.services.db_rol import DbRolFout, app_rol_inrichten, backup_rol_inrichten


class Command(BaseCommand):
    help = "Maak of herstel de app-databaserol zonder superuser en zet de rechten."

    def handle(self, *args: Any, **options: Any) -> None:
        if connection.vendor != "postgresql":
            self.stdout.write("Geen PostgreSQL: niets in te richten.")
            return
        app_url = os.environ.get("DATABASE_URL_APP", "")
        if not app_url:
            raise CommandError("DATABASE_URL_APP ontbreekt.")
        config = environ.Env.db_url_config(app_url)
        rol = str(config.get("USER") or "")
        wachtwoord = str(config.get("PASSWORD") or "") or None
        backup_url = os.environ.get("DATABASE_URL_BACKUP", "")
        backup = environ.Env.db_url_config(backup_url) if backup_url else None
        try:
            with transaction.atomic(), connection.cursor() as cursor:
                beschermd = app_rol_inrichten(cursor, rol, wachtwoord)
                if backup is not None:
                    backup_rol_inrichten(
                        cursor,
                        str(backup.get("USER") or ""),
                        str(backup.get("PASSWORD") or "") or None,
                    )
        except DbRolFout as fout:
            raise CommandError(str(fout)) from fout
        self.stdout.write(
            f"App-rol {rol} ingericht; alleen-toevoegen: {', '.join(beschermd) or 'geen'}."
        )
        if backup is not None:
            self.stdout.write(f"Backup-rol {backup.get('USER')} ingericht (alleen lezen).")
