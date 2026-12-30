"""Bouw gedeelde JS-copy buiten de bronboom, zonder database of publieke route."""

from __future__ import annotations

import gettext
import struct
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.test import override_settings
from django.utils import translation
from django.utils.translation.trans_real import DjangoTranslation
from django.views.i18n import JavaScriptCatalog

from core.language_assets import GENERATED_LANGUAGE_ASSET_DIR, LANGUAGE_ASSET_PATHS
from core.language_policy import SUPPORTED_LANGUAGES


def _validate_catalogs(locale: Path) -> None:
    for language in SUPPORTED_LANGUAGES:
        for domain in ("django", "djangojs"):
            source = locale / language / "LC_MESSAGES" / f"{domain}.po"
            compiled = source.with_suffix(".mo")
            if not source.is_file() or not compiled.is_file():
                raise CommandError(f"Ontbrekende catalogus: {source}")
            if compiled.stat().st_mtime < source.stat().st_mtime:
                raise CommandError(f"Verouderde catalogus: {compiled}; compileer opnieuw")
            try:
                with compiled.open("rb") as handle:
                    catalog = gettext.GNUTranslations(handle)
                if catalog.info().get("language") != language:
                    raise ValueError("Taalheader komt niet overeen met het bestandspad")
            except (OSError, ValueError, LookupError, EOFError, struct.error) as error:
                raise CommandError(f"Ongeldige catalogus: {compiled}: {error}") from error


def _render_catalogs(locale: Path) -> dict[str, bytes]:
    pending = {}
    # Eigen bronset: geen appcatalogi, tenantinhoud of extra LOCALE_PATHS meenemen.
    with (
        translation.override(translation.get_language()),
        override_settings(LOCALE_PATHS=[locale], LANGUAGE_CODE="nl"),
    ):
        for language, name in LANGUAGE_ASSET_PATHS.items():
            with translation.override(language):
                view = JavaScriptCatalog()
                view.translation = DjangoTranslation(
                    language, domain="djangojs", localedirs=[str(locale)]
                )
                pending[name] = view.render_to_response(view.get_context_data()).content
    return pending


class Command(BaseCommand):
    help = "Genereer vier statische JavaScript-taalcatalogi uit de eigen gettext-bestanden."
    requires_system_checks: list[str] = []

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--output", type=Path, default=GENERATED_LANGUAGE_ASSET_DIR)

    def handle(self, *args: Any, **options: Any) -> None:
        locale = Path(settings.BASE_DIR) / "locale"
        output = Path(options["output"])
        _validate_catalogs(locale)
        pending = _render_catalogs(locale)
        for name, contents in pending.items():
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(contents)
        self.stdout.write(f"Gebouwd: {len(pending)} taalcatalogi in {output}")
