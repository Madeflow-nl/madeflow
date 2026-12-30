"""Noodknop: log iedereen uit en pauzeer alle agent-sleutels in deze installatie.

    python manage.py noodknop --reden "vermoedelijke inbraak"

Zie accounts/services/noodknop.py en docs/features/beveiligingsmeldingen.md.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from accounts.services.noodknop import druk_noodknop


class Command(BaseCommand):
    help = "Log iedereen uit en pauzeer alle agent-sleutels (bij vermoeden van inbraak)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--reden", required=True, help="Waarom, komt in de logregel.")

    def handle(self, *args: Any, **options: Any) -> None:
        uitslag = druk_noodknop(f"handmatig: {options['reden']}")
        self.stdout.write(
            f"Noodknop ingedrukt: {uitslag.gebruikers} gebruikers uitgelogd, "
            f"{uitslag.sleutels} agent-sleutels gepauzeerd."
        )
