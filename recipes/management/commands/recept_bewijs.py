"""Bewijspagina recepten: database-getallen naast scherm- en servergetallen, groen/rood.

    python manage.py recept_bewijs --tenant <slug> --html ~/madeflow-mockups/bewijs-recepten.html
    python manage.py recept_bewijs --tenant <slug> --html <pad> --alleen-lezen   # zonder de ronde

De heen-en-terugronde slaat elk recept op en maakt een proef in een transactie die wordt
teruggedraaid: er blijft niets achter, maar er wordt wel geschreven. Alleen op test; op canary
of customers met --alleen-lezen.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.services.recept_bewijs import bewijs, bewijs_html


class Command(BaseCommand):
    help = "Maak de bewijspagina recepten (database naast scherm en server)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij.")
        parser.add_argument("--html", type=str, required=True, help="Pad van de pagina.")
        parser.add_argument(
            "--alleen-lezen", action="store_true", help="Zonder heen-en-terugronde."
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        data = bewijs(tenant, ronde_aan=not options["alleen_lezen"])
        pad = Path(options["html"]).expanduser()
        pad.write_text(bewijs_html(data), encoding="utf-8")
        self.stdout.write(f"{data['rood']} rood van {len(data['recepten'])} recepten: {pad}")
