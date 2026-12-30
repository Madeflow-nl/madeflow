"""Geplande receptversies op hun ingangsdatum in gebruik nemen (ADR-0023, COMMIT_B6).

    python manage.py recept_versies_activeren

Cron: elke dag kort na middernacht (deploy/zelf/crontab en scripts/crontab). Idempotent; een
versie die niet lukt blijft gepland en wordt de volgende ronde opnieuw geprobeerd. Exit 1 als er
iets mislukte, zodat de cron-log het laat zien.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError

from recipes.services.recept_in_gebruik import activeer_geplande


class Command(BaseCommand):
    help = "Neem geplande receptversies in gebruik waarvan de ingangsdatum is bereikt."

    def handle(self, *args: Any, **options: Any) -> None:
        uitkomst = activeer_geplande()
        self.stdout.write(f"{uitkomst['in_gebruik']} geplande versie(s) in gebruik genomen.")
        if uitkomst["botsing"]:
            self.stdout.write(
                f"{len(uitkomst['botsing'])} wachten op de bakker (recept na het plannen gewijzigd)."
            )
        if uitkomst["mislukt"]:
            for versie_id, fout in uitkomst["mislukt"]:
                self.stdout.write(f"mislukt: versie {versie_id}: {fout}")
            raise CommandError(f"{len(uitkomst['mislukt'])} versie(s) mislukt.", returncode=1)
