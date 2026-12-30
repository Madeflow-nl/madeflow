"""Exporteer de recepten van een bakkerij voor de heen-en-terugtest (alleen lezen).

    python manage.py recept_export --tenant <slug> --uit /pad/buiten/de/repo.json

Het bestand bevat echte receptuur: zet het nooit in de repo (publicatieregel). Daarna:
``RECEPT_EXPORT=<pad> python manage.py test recipes.tests.test_services_heen_en_terug``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.services.heen_en_terug import exporteer


class Command(BaseCommand):
    help = "Exporteer de recepten van een bakkerij (alleen lezen) voor de heen-en-terugtest."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, required=True, help="Slug van de bakkerij.")
        parser.add_argument("--uit", type=str, required=True, help="Pad buiten de repo.")

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError(f"Geen bakkerij met slug {options['tenant']}")
        uit = Path(options["uit"]).resolve()
        if Path(settings.BASE_DIR).resolve() in uit.parents:
            raise CommandError("Schrijf de export buiten de repo (echte receptuur).")
        data = exporteer(tenant)
        uit.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        self.stdout.write(f"{len(data['recepten'])} recepten naar {uit}")
