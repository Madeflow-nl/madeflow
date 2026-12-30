"""Gettext vindt toepassingscopy zonder test- of bouwruis."""

from __future__ import annotations

import gettext
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from scripts.i18n_extract import extract_catalogs

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "i18n_extract.py"


class ExtractCatalogTests(SimpleTestCase):
    def write(self, root: Path, name: str, text: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run_extract(self, root: Path) -> dict[str, str]:
        result = subprocess.run(  # noqa: S603 - vast lokaal script met tijdelijke proefbron.
            [sys.executable, str(SCRIPT), "--root", str(root)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return {
            str(path.relative_to(root)): path.read_text(encoding="utf-8")
            for path in sorted((root / "locale").rglob("*.po"))
        }

    def seed(self, root: Path) -> None:
        self.write(root, "app/copy.py", 'gettext("Pythonproef")\nTECHNICAL_ID = "paid"\n')
        self.write(
            root,
            "app/templates/proef.html",
            '{% load i18n %}{% translate "Templateproef" %}\n'
            '<button x-data="{label: \'{% translate "Alpineproef" %}\'}" x-text="label"></button>\n',
        )
        self.write(root, "static/js/proef.js", 'gettext("Browserproef");\n')
        for name in (
            "docs/sample.py",
            "scripts/check_language_image.py",
            "test-results/sample.js",
            "playwright-report/sample.html",
            "vendor/sample.py",
            "node_modules/sample.js",
            "venv/sample.py",
            ".venv/sample.py",
            "staticfiles/sample.js",
            "generated-static/sample.js",
            "app/tests_sample.py",
            "app/tests.py",
            "app/test_sample.py",
            "app/tests/sample.py",
            "app/fixtures/sample.py",
            "static/js/sample.bundle.js",
            "static/js/sample.min.js",
        ):
            self.write(root, name, 'gettext("UITGESLOTEN");\n')

    def test_sources_domains_and_exclusions(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw)
            self.seed(root)
            catalogs = self.run_extract(root)
            self.assertEqual(len(catalogs), 8)
            for name, contents in catalogs.items():
                with self.subTest(catalog=name):
                    self.assertNotIn("UITGESLOTEN", contents)
                    self.assertNotIn('msgid "paid"', contents)
                    self.assertNotIn("POT-Creation-Date", contents)
                    self.assertNotRegex(contents, r"(?m)^#:.*:\d+", msg=contents)
                    if name.endswith("django.po"):
                        for phrase in ("Pythonproef", "Templateproef", "Alpineproef"):
                            self.assertIn(f'msgid "{phrase}"', contents)
                        self.assertNotIn('msgid "Browserproef"', contents)
                    else:
                        self.assertIn('msgid "Browserproef"', contents)
                        self.assertIn("#: static/js/proef.js", contents)
                        self.assertNotIn('msgid "Pythonproef"', contents)

    def test_repeat_preserves_translation_review_metadata_and_stable_references(self) -> None:
        with TemporaryDirectory() as raw:
            root = Path(raw)
            self.seed(root)
            self.run_extract(root)
            name = "locale/fr/LC_MESSAGES/django.po"
            path = root / name
            contents = (
                path.read_text(encoding="utf-8")
                .replace('msgid "Pythonproef"\nmsgstr ""', 'msgid "Pythonproef"\nmsgstr "Bonjour"')
                .replace("YEAR-MO-DA HO:MI+ZONE", "2026-10-01 12:00+0000")
            )
            path.write_text(contents, encoding="utf-8")
            first = self.run_extract(root)
            # Een andere extractiedatum en gewijzigde regelnummers mogen geen ruis opleveren.
            path.write_text(
                first[name].replace(
                    '"Project-Id-Version:',
                    '"POT-Creation-Date: 2040-01-01 00:00+0000\\n"\n' '"Project-Id-Version:',
                ),
                encoding="utf-8",
            )
            self.write(root, "app/copy.py", '\n\ngettext("Pythonproef")\n')
            self.assertEqual(first, self.run_extract(root))
            self.assertIn('msgstr "Bonjour"', first[name])
            self.assertIn("2026-10-01 12:00+0000", first[name])

    def test_missing_gettext_fails_before_writing_catalogs(self) -> None:
        with (
            TemporaryDirectory() as raw,
            patch("scripts.i18n_extract.shutil.which", return_value=None),
        ):
            with self.assertRaisesMessage(CommandError, "gettext"):
                extract_catalogs(Path(raw))
            self.assertFalse((Path(raw) / "locale").exists())


class CatalogBootstrapTests(SimpleTestCase):
    def compile(self, source: Path, target: Path) -> gettext.GNUTranslations:
        command = shutil.which("msgfmt")
        self.assertIsNotNone(command, "GNU gettext is vereist voor cataloguscontrole")
        assert command is not None
        subprocess.run(  # noqa: S603 - vast gettext-programma, uitsluitend lokale proefbestanden.
            [command, "--check", "--check-format", "-o", str(target), str(source)],
            capture_output=True,
            check=True,
        )
        with target.open("rb") as handle:
            return gettext.GNUTranslations(handle)

    def test_all_eight_inputs_compile_and_use_their_language_plural_rule(self) -> None:
        locale = SCRIPT.parents[1] / "locale"
        with TemporaryDirectory() as raw:
            target = Path(raw)
            for language in ("nl", "en", "de", "fr"):
                for domain in ("django", "djangojs"):
                    with self.subTest(language=language, domain=domain):
                        source = locale / language / "LC_MESSAGES" / f"{domain}.po"
                        compiled = self.compile(source, target / "base.mo")
                        self.assertEqual(compiled.info()["language"], language)
                        fixture = target / "plural.po"
                        fixture.write_text(
                            source.read_text(encoding="utf-8")
                            + (
                                '\n#, python-format\nmsgid "%(n)d artikel"\n'
                                'msgid_plural "%(n)d artikelen"\n'
                                f'msgstr[0] "%(n)d {language}-one"\n'
                                f'msgstr[1] "%(n)d {language}-many"\n'
                            ),
                            encoding="utf-8",
                        )
                        translated = self.compile(fixture, target / "plural.mo")
                        for count in (0, 1, 2):
                            form = (
                                "one" if count == 1 or (language == "fr" and count == 0) else "many"
                            )
                            self.assertEqual(
                                translated.ngettext("%(n)d artikel", "%(n)d artikelen", count)
                                % {"n": count},
                                f"{count} {language}-{form}",
                            )

    def test_missing_broken_plural_or_invalid_utf8_cannot_compile(self) -> None:
        header = (SCRIPT.parents[1] / "locale/fr/LC_MESSAGES/django.po").read_bytes()
        with TemporaryDirectory() as raw:
            source, target = Path(raw) / "bad.po", Path(raw) / "bad.mo"
            with self.assertRaises(subprocess.CalledProcessError):
                self.compile(source, target)
            for contents in (
                header.replace(b"plural=(n > 1)", b"plural=broken"),
                header + b'\nmsgid "proef"\nmsgstr "\xff"\n',
            ):
                source.write_bytes(contents)
                with self.assertRaises((subprocess.CalledProcessError, ValueError, UnicodeError)):
                    self.compile(source, target)
