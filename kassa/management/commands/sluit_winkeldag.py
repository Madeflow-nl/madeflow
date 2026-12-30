"""Boek na sluitingstijd het vrije restant van de dag als derving (winkelpot)."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from kassa.services.dagafsluiting_auto import sluit_alle_dagen_automatisch


class Command(BaseCommand):
    help = "Boek per bakkerij met de winkelpot aan het vrije restant van vandaag als derving."

    def handle(self, *args: Any, **options: Any) -> None:
        geboekt = sluit_alle_dagen_automatisch()
        self.stdout.write(f"Derving geboekt voor producten: {geboekt}")
