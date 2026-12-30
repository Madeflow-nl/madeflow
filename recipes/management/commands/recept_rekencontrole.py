"""Rekencontrole: recepten meten en twee metingen vergelijken.

Gebruik:
    python manage.py recept_rekencontrole meet --tenant <slug> --uit ~/madeflow-kopie/<datum>/voor_A.json
    python manage.py recept_rekencontrole vergelijk voor_A.json na_A2.json

``vergelijk`` eindigt met exit 1 als er verschillen zijn. Alleen lezen; draai
``meet`` op een kopie van productie (docs/runbooks/kopie-productie-zonder-persoonsgegevens.md).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from recipes.services.rekencontrole import meet_recepten, vergelijk_metingen


class Command(BaseCommand):
    help = "Meet alle recepten van een bakkerij of vergelijk twee metingen."

    def add_arguments(self, parser: CommandParser) -> None:
        sub = parser.add_subparsers(dest="actie", required=True)
        meet = sub.add_parser("meet", help="Reken alle actieve recepten door.")
        meet.add_argument("--tenant", required=True, help="Slug van de bakkerij.")
        meet.add_argument("--uit", required=True, help="Pad voor het JSON-bestand.")
        vergelijk = sub.add_parser("vergelijk", help="Vergelijk twee metingen.")
        vergelijk.add_argument("oud")
        vergelijk.add_argument("nieuw")

    def handle(self, *args: Any, **options: Any) -> None:
        if options["actie"] == "meet":
            self._meet(options["tenant"], Path(options["uit"]).expanduser())
        else:
            self._vergelijk(Path(options["oud"]).expanduser(), Path(options["nieuw"]).expanduser())

    def _meet(self, slug: str, uit: Path) -> None:
        tenant = Tenant.objects.filter(slug=slug).first()
        if tenant is None:
            raise CommandError(f"Onbekende bakkerij: {slug}")
        meting = meet_recepten(tenant)
        uit.parent.mkdir(parents=True, exist_ok=True)
        uit.write_text(json.dumps(meting, ensure_ascii=False, indent=1, sort_keys=True))
        fouten = sum(1 for r in meting["recepten"].values() if "fout" in r)
        self.stdout.write(
            f"{len(meting['recepten'])} recepten gemeten ({fouten} met fout) -> {uit}"
        )

    def _vergelijk(self, oud: Path, nieuw: Path) -> None:
        verschillen = vergelijk_metingen(json.loads(oud.read_text()), json.loads(nieuw.read_text()))
        if not verschillen:
            self.stdout.write("Geen verschillen.")
            return
        for v in verschillen:
            self.stdout.write(f"{v.recept} | {v.veld} | {v.oud} -> {v.nieuw}")
        raise CommandError(f"{len(verschillen)} verschillen gevonden.", returncode=1)
