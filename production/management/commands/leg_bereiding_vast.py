"""Leg het baktotaal vast voor bereidingen waarvan het vastlegmoment is bereikt."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from production.services.bereide_stand import leg_openstaande_vast


class Command(BaseCommand):
    help = "Leg per bakkerij het baktotaal vast zodra het deeg van een bereiding vastligt."

    def handle(self, *args: Any, **options: Any) -> None:
        nieuw = leg_openstaande_vast()
        self.stdout.write(f"Bereidingen vastgelegd: {nieuw}")
