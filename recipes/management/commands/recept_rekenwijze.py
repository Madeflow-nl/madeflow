"""Rekenwijze per bakkerij: overzicht, bijwerken en herstel per recept (ADR-0027).

    python manage.py recept_rekenwijze --tenant <slug>                  # droogloop (geen vlag): alleen lezen
    python manage.py recept_rekenwijze --tenant <slug> --bijwerken      # veld opnieuw vastleggen
    python manage.py recept_rekenwijze --tenant <slug> --herstel --recept 12

    python manage.py recept_rekenwijze --tenant <slug> --voorstel       # met wat herstel zou doen

Zonder vlag leest het commando alleen: het telt en noemt elk recept zonder rekenwijze met de
reden. Met --voorstel rekent het per recept voor wat herstel zou doen; daarvoor slaat het het
recept op proef op binnen een transactie die wordt teruggedraaid. In de database blijft niets
achter, maar het schrijft wel naar de database en naar het applicatielog: niet gebruiken waar
alleen gelezen mag worden. Herstel slaat één recept echt opnieuw op; dat kan veranderen wat
productie afweegt en gebeurt daarom alleen per recept en nooit vanzelf.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.models import Recipe
from recipes.services.rekenwijze_overzicht import (
    Voorstel,
    herstel,
    herstelvoorstel,
    overzicht,
    werk_bij,
)


class Command(BaseCommand):
    help = "Toon of herstel de rekenwijze van de recepten van een bakkerij."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij.")
        parser.add_argument("--bijwerken", action="store_true", help="Leg het veld opnieuw vast.")
        parser.add_argument(
            "--voorstel",
            action="store_true",
            help="Toon per recept wat herstel zou doen (proefopslag die wordt teruggedraaid).",
        )
        parser.add_argument("--herstel", action="store_true", help="Sla één recept opnieuw op.")
        parser.add_argument("--recept", type=int, default=None, help="Id van het recept.")

    def _toon(self, voorstel: Voorstel) -> None:
        if voorstel.fout:
            self.stdout.write(f"    niet opnieuw op te slaan: {voorstel.fout}")
            return
        na = voorstel.rekenwijze_na or f"blijft leeg ({voorstel.reden_na})"
        self.stdout.write(
            f"    na opnieuw opslaan: {na}; {len(voorstel.verschillen)} verschil(len)"
        )
        for v in voorstel.verschillen[:12]:
            self.stdout.write(f"      {v.veld}: {v.oud} -> {v.nieuw}")
        if len(voorstel.verschillen) > 12:
            self.stdout.write(f"      ... en {len(voorstel.verschillen) - 12} meer")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            tenant = Tenant.objects.get(slug=options["tenant"])
        except Tenant.DoesNotExist as err:
            raise CommandError(f"Bakkerij '{options['tenant']}' niet gevonden.") from err

        if options["herstel"]:
            if options["recept"] is None:
                raise CommandError("Herstel kan alleen per recept: geef --recept <id>.")
            try:
                recept = Recipe.objects.get(pk=options["recept"], tenant=tenant)
            except Recipe.DoesNotExist as err:
                raise CommandError("Dit recept hoort niet bij deze bakkerij.") from err
            self.stdout.write(f"Herstel {recept.name}:")
            self._toon(herstel(recept))
            return

        if options["bijwerken"]:
            self.stdout.write(f"{werk_bij(tenant)} recepten opnieuw vastgelegd.")

        stand = overzicht(tenant)
        self.stdout.write(
            f"{stand.tenant}: {stand.pct} procent, {stand.gram} gewicht, "
            f"{len(stand.zonder)} zonder rekenwijze, {len(stand.verouderd)} niet bijgewerkt"
        )
        for naam in stand.verouderd:
            self.stdout.write(f"  niet bijgewerkt: {naam} (draai --bijwerken)")
        for z in stand.zonder:
            staat = "actief" if z.actief else "gearchiveerd"
            self.stdout.write(f"  {z.naam} (id {z.recept_id}, {staat}): {z.reden}")
            if options["voorstel"]:
                self._toon(herstelvoorstel(Recipe.objects.get(pk=z.recept_id)))
