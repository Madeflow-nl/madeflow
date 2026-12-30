"""Startversies voor receptversies (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B3).

    python manage.py recept_startversies controleer --tenant <slug>   # rondgang, schrijft niets
    python manage.py recept_startversies maak --tenant <slug>         # v1 per recept (idempotent)

``controleer`` herstelt elk recept uit zijn eigen snapshot binnen een teruggedraaide transactie en
meldt elk verschil; exit 1 bij verschillen. Pas als dat schoon is mag de schakelaar aan.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.services.recept_versie import controleer_rondgang, maak_startversies


class Command(BaseCommand):
    help = "Controleer de rondgang snapshot -> herstel, of maak startversies."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("actie", choices=["controleer", "maak"])
        parser.add_argument("--tenant", required=True)

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Onbekende bakkerij: {options['tenant']}")
        if options["actie"] == "maak":
            self.stdout.write(f"{maak_startversies(tenant)} startversie(s) aangemaakt.")
            return
        afwijkingen = controleer_rondgang(tenant)
        if not afwijkingen:
            self.stdout.write("Rondgang schoon: elk recept komt na herstel exact terug.")
            return
        for naam, verschillen in afwijkingen.items():
            for v in verschillen[:5]:
                self.stdout.write(
                    f"{naam} | {v['soort']} {v['naam']} {v['veld']} | {v['oud']} -> {v['nieuw']}"
                )
        raise CommandError(f"{len(afwijkingen)} recept(en) komen niet exact terug.", returncode=1)
