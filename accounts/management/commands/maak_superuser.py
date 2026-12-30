"""Promoveer een bestaand account tot superuser, alleen met bevestigd 2FA-apparaat.

    python manage.py maak_superuser <gebruikersnaam>

Zie accounts/services/superuser.py en docs/features/2fa-per-rol.md.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError, CommandParser

from accounts.services.superuser import SuperuserGeweigerd, promoveer_tot_superuser


class Command(BaseCommand):
    help = "Maak een bestaand account superuser; weigert zonder bevestigd 2FA-apparaat."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("gebruikersnaam")

    def handle(self, *args: Any, **options: Any) -> None:
        naam = options["gebruikersnaam"]
        user = User.objects.filter(username=naam).first()
        if user is None:
            raise CommandError(f"Geen account met gebruikersnaam '{naam}'.")
        if user.is_superuser:
            self.stdout.write(f"'{naam}' is al superuser.")
            return
        try:
            promoveer_tot_superuser(user)
        except SuperuserGeweigerd as e:
            raise CommandError(str(e)) from e
        self.stdout.write(f"'{naam}' is nu superuser.")
