"""Kopieer een keuzelijst als sjabloon naar een andere zaak (ADR-0025 Regel 7).

    python manage.py kopieer_keuzelijst --van <slug> --lijst <naam> --naar <slug>

Alleen lijst, keuzes en meerprijzen; geen koppelingen en geen bestellingen.
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from products.models import Keuzelijst
from products.services.keuzes_sjabloon import kopieer_keuzelijst


class Command(BaseCommand):
    help = "Kopieer een keuzelijst (met keuzes en meerprijzen) naar een andere zaak."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--van", required=True, help="Slug van de bronzaak.")
        parser.add_argument("--lijst", required=True, help="Naam van de keuzelijst.")
        parser.add_argument("--naar", required=True, help="Slug van de doelzaak.")

    def handle(self, *args: Any, **options: Any) -> None:
        try:
            van = Tenant.objects.get(slug=options["van"])
            naar = Tenant.objects.get(slug=options["naar"])
        except Tenant.DoesNotExist as exc:
            raise CommandError("Onbekende zaak.") from exc
        lijst = Keuzelijst.objects.for_tenant(van).filter(naam=options["lijst"]).first()
        if lijst is None:
            raise CommandError(f"Geen keuzelijst '{options['lijst']}' bij {van.slug}.")
        try:
            kopie = kopieer_keuzelijst(lijst, naar)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            f"Gekopieerd: {kopie.naam} ({kopie.keuzes.count()} keuzes) naar {naar.slug}"
        )
