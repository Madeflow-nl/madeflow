"""Controleer al het maatwerk vóór een deploy: ``python manage.py check_maatwerk``.

docs/features/website-stekkerdoos.md, "Maatwerk in de bestelmodule". Per klantmap in
``settings.MAATWERK_DIR``: elk sjabloon moet laden (geen syntaxfout), een eigen voet moet de
juridische links houden, en de map moet bij een bestaande tenant horen. Eindigt met code 1 bij
een fout, zodat een deploy stopt in plaats van een winkel met een gat.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.template.loader import get_template

from core.models import Tenant
from shop.services.ontwerpen import _VEILIG

# Een eigen voet vervangt de gewone; deze links moeten er dan zelf in staan.
VOET_VERPLICHT = ("shop-privacy", "shop-terms", "shop-cookies", "toon_herroepen_link")


class Command(BaseCommand):
    help = "Controleer de sjablonen in de privé-maatwerkmap (syntaxis, juridische links, tenant)."

    def handle(self, *args: Any, **opties: Any) -> None:
        basis = Path(settings.MAATWERK_DIR) / "templates" / "maatwerk"
        if not basis.is_dir():
            self.stdout.write("Geen maatwerkmap; niets te controleren.")
            return
        fouten: list[str] = []
        for map_ in sorted(p for p in basis.iterdir() if p.is_dir()):
            fouten += self._controleer(map_)
        if fouten:
            for f in fouten:
                self.stderr.write(f"FOUT {f}")
            raise CommandError(f"{len(fouten)} fout(en) in het maatwerk.")
        self.stdout.write(self.style.SUCCESS("Maatwerk in orde."))

    def _controleer(self, map_: Path) -> list[str]:
        slug = map_.name
        if not _VEILIG.match(slug):
            return [f"{slug}: mapnaam mag alleen a-z, 0-9 en - bevatten"]
        fouten = []
        if not Tenant.objects.filter(slug=slug).exists():
            fouten.append(f"{slug}: geen tenant met deze slug")
        for bestand in sorted(map_.glob("*.html")):
            try:
                get_template(f"maatwerk/{slug}/{bestand.name}")
            except Exception as e:  # noqa: BLE001 - elke laadfout is een deployfout
                fouten.append(f"{slug}/{bestand.name}: {e}")
        voet = map_ / "_voet.html"
        if voet.is_file():
            tekst = voet.read_text()
            for nodig in VOET_VERPLICHT:
                if nodig not in tekst:
                    fouten.append(f"{slug}/_voet.html: mist {nodig}")
        self.stdout.write(f"{slug}: {len(list(map_.glob('*.html')))} sjablonen bekeken")
        return fouten
