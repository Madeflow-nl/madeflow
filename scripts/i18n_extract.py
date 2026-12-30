"""Begrensde, herhaalbare extractie van Nederlandse broncopy."""

from __future__ import annotations

import argparse
import re
import shutil
from contextlib import chdir
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.management.commands.makemessages import Command
from django.test import override_settings

LANGUAGES = ("nl", "en", "de", "fr")
DOMAINS = ("django", "djangojs")
IGNORE = (
    "docs",
    "scripts",  # Technische build-/controlehulpmiddelen zijn geen applicatiecopy.
    "vendor",
    "node_modules",
    "venv",
    ".venv",
    "locale",
    "migrations",
    "staticfiles",
    "generated-static",
    "media",
    "artifacts",
    "backup",
    "backups",
    "tests",
    "tests-browser",
    "test-results",
    "playwright-report",
    "tests.py",
    "tests_*.py",
    "test_*.py",
    "fixtures",
    "*.bundle.js",
    "*.min.js",
)


def extract_catalogs(root: Path) -> None:
    """Markeer alleen broncopy; de vertaling/review blijft een afzonderlijke stap."""
    missing = [
        name for name in ("xgettext", "msguniq", "msgmerge", "msgattrib") if not shutil.which(name)
    ]
    if missing:
        raise CommandError(f"GNU gettext ontbreekt: {', '.join(missing)}")
    root = root.resolve(strict=True)
    locale = root / "locale"
    locale.mkdir(exist_ok=True)
    with chdir(root), override_settings(LOCALE_PATHS=[locale]):
        for domain in DOMAINS:
            call_command(
                Command(),
                domain=domain,
                locale=list(LANGUAGES),
                ignore_patterns=list(IGNORE),
                no_wrap=True,
                add_location="file",
                no_obsolete=True,
                verbosity=0,
            )
            for language in LANGUAGES:
                catalog = locale / language / "LC_MESSAGES" / f"{domain}.po"
                if catalog.exists():
                    source = catalog.read_text(encoding="utf-8")
                    stable = re.sub(r'^"POT-Creation-Date:.*\n', "", source, flags=re.MULTILINE)
                    catalog.write_text(stable, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    # Geen applicatie-, database- of productieconfiguratie nodig voor bronextractie.
    settings.configure(USE_I18N=True)
    extract_catalogs(args.root)


if __name__ == "__main__":
    main()
