"""Talenpakket EN/DE/FR vrijgeven of intrekken, standaard droog (COMMIT_95).

Gebruik::

    manage.py release_languages --tenant <slug> --actor <superuser> \\
        --release-version <versie> --evidence pad/bewijs.json
    manage.py release_languages ... --apply --checksum <sha256 uit de droge run>
    manage.py release_languages --tenant <slug> --actor <superuser> --withdraw --reason "..."

De droge run toont het readiness-rapport en de checksum van het manifest, nooit klantdata.
Zie core/services/language_release.py en docs/features/meertaligheid.md.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError, CommandParser

from core.models import Tenant
from core.services.language_release import (
    LanguageReleaseError,
    release_language_pack,
    withdraw_language_pack,
)

# Rij-ID's van de dekkingskaart; docs/ zit niet in de Docker-image, dit bestand wel.
DEKKING = Path(settings.BASE_DIR) / "i18n/dekking_rijen.json"


def _catalog_check() -> object:
    from scripts.i18n_check import check_catalogs

    return check_catalogs(Path(settings.BASE_DIR))


class Command(BaseCommand):
    help = "Talenpakket vrijgeven (droog tenzij --apply met checksum) of intrekken."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", required=True, help="Exacte tenant-slug.")
        parser.add_argument("--actor", required=True, help="Gebruikersnaam (superuser).")
        parser.add_argument("--release-version", default="", help="Releaseversie van de code.")
        parser.add_argument("--evidence", default="", help="Pad naar het bewijsmanifest.")
        parser.add_argument("--apply", action="store_true", help="Echt vrijgeven.")
        parser.add_argument("--checksum", default="", help="SHA-256 uit de droge run.")
        parser.add_argument("--withdraw", action="store_true", help="Terug naar alleen NL.")
        parser.add_argument("--reason", default="", help="Reden bij intrekken.")

    def handle(self, *args: Any, **options: Any) -> None:
        # audit: per vrijgave of intrekking in core/services/language_release.py.
        tenant = Tenant.objects.filter(slug=options["tenant"]).first()
        if tenant is None:
            raise CommandError("Onbekende tenant.")
        actor = User.objects.filter(username=options["actor"]).first()
        try:
            if options["withdraw"]:
                changed = withdraw_language_pack(
                    tenant=tenant, actor=actor, reason=options["reason"]
                )
                self.stdout.write(f"ingetrokken={changed} tenant={tenant.slug}")
                return
            if not options["release_version"] or not options["evidence"]:
                raise CommandError("--release-version en --evidence zijn verplicht.")
            result = release_language_pack(
                tenant=tenant,
                actor=actor,
                release_version=options["release_version"],
                evidence_path=Path(options["evidence"]),
                dekking=DEKKING,
                catalog_check=_catalog_check,
                checksum=options["checksum"],
                apply=options["apply"],
            )
        except LanguageReleaseError as exc:
            raise CommandError(f"Vrijgave geweigerd: {exc.code}; niets geschreven.") from exc
        mode = "apply" if options["apply"] else "dry-run"
        self.stdout.write(f"{mode} tenant={tenant.slug} checksum={result.checksum}")
        if result.report is not None:
            for line in result.report.lines():
                self.stdout.write(line)
        self.stdout.write(f"applied={result.applied} language_pack={result.language_pack}")
