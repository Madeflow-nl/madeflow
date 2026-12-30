"""De build levert vaste taalassets zonder tenantdata of runtime-endpoint."""

from __future__ import annotations

import os
import shutil
import subprocess
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from django.utils import translation

from core.language_policy import SUPPORTED_LANGUAGES


class LanguageAssetTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "output"
        source_root = Path(settings.BASE_DIR) / "locale"
        command = shutil.which("msgfmt")
        self.assertIsNotNone(command)
        assert command is not None
        for language in SUPPORTED_LANGUAGES:
            for domain in ("django", "djangojs"):
                source = self.root / "locale" / language / "LC_MESSAGES" / f"{domain}.po"
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(
                    (source_root / language / "LC_MESSAGES" / f"{domain}.po").read_text()
                    + (
                        '\nmsgid "BuildproefWelkom"\n'
                        f'msgstr "{language}-welcome"\n'
                        '\nmsgctxt "buildproef"\nmsgid "BuildproefOpen"\n'
                        f'msgstr "{language}-open"\n'
                        '\n#, python-format\nmsgid "%(n)s buildproefartikel"\n'
                        'msgid_plural "%(n)s buildproefartikelen"\n'
                        f'msgstr[0] "%(n)s {language}-one"\n'
                        f'msgstr[1] "%(n)s {language}-many"\n'
                    ),
                    encoding="utf-8",
                )
                subprocess.run(  # noqa: S603 - vast gettext-programma met eigen proefbestanden.
                    [command, "--check", "-o", str(source.with_suffix(".mo")), str(source)],
                    capture_output=True,
                    check=True,
                )

    def build(self) -> dict[str, bytes]:
        with override_settings(BASE_DIR=self.root):
            call_command("build_language_assets", output=self.output, stdout=StringIO())
        return {str(p.relative_to(self.output)): p.read_bytes() for p in self.output.rglob("*.js")}

    def test_four_deterministic_assets_contain_own_translations_and_plurals(self) -> None:
        with translation.override("de"):
            first = self.build()
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(first, self.build())
        self.assertEqual(set(first), {f"i18n/{language}.js" for language in SUPPORTED_LANGUAGES})
        for language in SUPPORTED_LANGUAGES:
            with self.subTest(language=language):
                script = first[f"i18n/{language}.js"].decode("utf-8")
                self.assertIn(f'"BuildproefWelkom": "{language}-welcome"', script)
                self.assertIn(f"{language}-one", script)
                self.assertIn(f"{language}-many", script)
                self.assertIn("django.ngettext", script)
                self.assertIn("django.pgettext", script)
                self.assertNotIn("<html", script)
                self.assertNotIn("<script", script)
                self.assertNotIn('"Choose a time"', script)  # Django admin is geen projectcopy.

    def test_missing_input_fails_before_any_output(self) -> None:
        source = self.root / "locale/fr/LC_MESSAGES/djangojs.po"
        source.unlink()
        with self.assertRaisesMessage(CommandError, "Ontbrekende catalogus"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_missing_server_compile_is_not_hidden_by_django_fallback(self) -> None:
        (self.root / "locale/de/LC_MESSAGES/django.mo").unlink()
        with self.assertRaisesMessage(CommandError, "Ontbrekende catalogus"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_stale_compile_requires_recompilation(self) -> None:
        source = self.root / "locale/nl/LC_MESSAGES/djangojs.po"
        later = source.with_suffix(".mo").stat().st_mtime + 60
        os.utime(source, (later, later))
        with self.assertRaisesMessage(CommandError, "Verouderde catalogus"):
            self.build()
        self.assertFalse(self.output.exists())

    def test_broken_compile_preserves_previous_output(self) -> None:
        before = self.build()
        (self.root / "locale/fr/LC_MESSAGES/djangojs.mo").write_bytes(b"broken")
        with self.assertRaisesMessage(CommandError, "Ongeldige catalogus"):
            self.build()
        self.assertEqual(
            before,
            {str(p.relative_to(self.output)): p.read_bytes() for p in self.output.rglob("*.js")},
        )
