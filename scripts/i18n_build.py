"""Compileer uitsluitend projectcatalogi, zonder runtimeconfiguratie of geheimen."""

from __future__ import annotations

import argparse
import shutil
import subprocess
from pathlib import Path

import django
from django.conf import settings
from django.core.management import call_command

from core.language_assets import GENERATED_LANGUAGE_ASSET_DIR
from core.language_policy import LANGUAGE_CHOICES, SUPPORTED_LANGUAGES


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, default=GENERATED_LANGUAGE_ASSET_DIR)
    args = parser.parse_args()
    command = shutil.which("msgfmt")
    if command is None:
        parser.error("GNU gettext (msgfmt) ontbreekt")
    locale = args.root / "locale"
    for language in SUPPORTED_LANGUAGES:
        for domain in ("django", "djangojs"):
            source = locale / language / "LC_MESSAGES" / f"{domain}.po"
            subprocess.run(  # noqa: S603 - vast gettext-programma met expliciete projectpaden.
                [
                    command,
                    "--check",
                    "--check-format",
                    "-o",
                    str(source.with_suffix(".mo")),
                    str(source),
                ],
                check=True,
            )
    settings.configure(
        BASE_DIR=args.root,
        USE_I18N=True,
        LANGUAGE_CODE="nl",
        LANGUAGES=LANGUAGE_CHOICES,
        LOCALE_PATHS=[locale],
        INSTALLED_APPS=[],
    )
    django.setup()
    from core.management.commands.build_language_assets import Command

    call_command(Command(), output=args.output)


if __name__ == "__main__":
    main()
