"""Importeer een leverancierscatalogus (JSON) als producten met varianten.

Usage:
    python manage.py import_catalogus --tenant mijn-bakkerij koffie.json          # dry-run
    python manage.py import_catalogus --tenant mijn-bakkerij koffie.json --apply  # echt

Standaard een dry-run: het command toont wat er zou gebeuren en schrijft niets.
Bewust per tenant en zonder standaard: zonder ``--tenant`` stopt het. Alle logica
zit in ``products/services/catalog_import.py``; dit command leest alleen het
bestand, roept de service aan en drukt het rapport af.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from products.services.catalog_import import ImportRapport, importeer_catalogus


class Command(BaseCommand):
    help = "Importeer een catalogus-JSON als producten met varianten (standaard een dry-run)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("bestand", type=str, help="Pad naar het catalogus-JSON-bestand.")
        parser.add_argument(
            "--tenant", type=str, required=True, help="Slug van de bakkerij (verplicht)."
        )
        parser.add_argument(
            "--apply", action="store_true", help="Voer de import echt uit (zonder: dry-run)."
        )

    def handle(self, *args: object, **options: object) -> None:
        tenant_slug = str(options["tenant"])
        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist as err:
            raise CommandError(f"Tenant '{tenant_slug}' bestaat niet.") from err

        data = self._lees(Path(str(options["bestand"])))
        try:
            rapport = importeer_catalogus(tenant, data, toepassen=bool(options["apply"]))
        except ValueError as err:
            raise CommandError(f"Import gestopt, niets opgeslagen: {err}") from err
        self._druk_af(rapport)

    @staticmethod
    def _lees(pad: Path) -> dict[str, object]:
        try:
            data = json.loads(pad.read_text(encoding="utf-8"))
        except FileNotFoundError as err:
            raise CommandError(f"Bestand '{pad}' bestaat niet.") from err
        except json.JSONDecodeError as err:
            raise CommandError(f"Bestand '{pad}' is geen geldige JSON: {err.msg}.") from err
        if not isinstance(data, dict):
            raise CommandError(f"Bestand '{pad}' moet een JSON-object zijn.")
        return data

    def _druk_af(self, rapport: ImportRapport) -> None:
        for status, skus in (
            ("NIEUW", rapport.nieuw),
            ("GEWIJZIGD", rapport.gewijzigd),
            ("ONGEWIJZIGD", rapport.ongewijzigd),
        ):
            for sku in skus:
                self.stdout.write(f"{status} {sku}")
        for regel in rapport.voorraad_later_tellen:
            self.stdout.write(f"VOORRAAD LATER TELLEN {regel}")
        prefix = "" if rapport.toegepast else "DRY-RUN, niets opgeslagen. "
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}{len(rapport.nieuw)} nieuw, {len(rapport.gewijzigd)} gewijzigd, "
                f"{len(rapport.ongewijzigd)} ongewijzigd."
            )
        )
