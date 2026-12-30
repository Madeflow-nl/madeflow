"""Reken de proefchips van alle open proeven en geplande versies opnieuw uit.

Eenmalig na de release met de productowner "3a" (10 dec 2026): chips die vóór die release zijn opgeslagen,
zetten het oude gewicht nog op de schaal van de proef ("Water 632 g" waar v1 650 g heeft).
Daarna houdt het in gebruik nemen ze zelf bij.

Usage:
    python manage.py recept_proefchips_verversen               # alle bakkerijen, droog
    python manage.py recept_proefchips_verversen --opslaan     # echt bijwerken
    python manage.py recept_proefchips_verversen --tenant <slug> --opslaan
"""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction

from core.models import Tenant
from recipes.models import Recipe
from recipes.models_versie import RecipeVersionStatus
from recipes.services.recept_proef import ververs_open_proeven


class _Droog(Exception):
    """Draait de transactie van een droge run terug."""


class Command(BaseCommand):
    help = "Reken de proefchips van open proeven opnieuw uit tegenover de versie in gebruik."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, default=None, help="Slug (standaard: alle).")
        parser.add_argument(
            "--opslaan", action="store_true", help="Echt bijwerken (zonder: alleen tellen)."
        )

    def handle(self, *args: object, **options: object) -> None:
        slug = options["tenant"]
        if slug:
            if not Tenant.objects.filter(slug=slug).exists():
                raise CommandError(f"Tenant '{slug}' niet gevonden.")
        recepten = Recipe.objects.filter(
            versions__status__in=[RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND],
            versions__hoort_bij__isnull=True,
        ).distinct()
        if slug:
            recepten = recepten.filter(tenant__slug=slug)
        totaal = 0
        try:
            with transaction.atomic():
                for recept in recepten.select_related("tenant"):
                    n = ververs_open_proeven(recept)
                    if n:
                        totaal += n
                        self.stdout.write(f"{recept.tenant.slug}: {recept.name} ({n})")
                if not options["opslaan"]:
                    raise _Droog
        except _Droog:
            self.stdout.write(f"Droog: {totaal} versie(s) zouden bijgewerkt worden.")
            return
        self.stdout.write(self.style.SUCCESS(f"{totaal} versie(s) bijgewerkt."))
