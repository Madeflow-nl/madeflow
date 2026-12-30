"""Taalbestanden zijn image-inhoud, ook zonder web-entrypoint of geheimen."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from core.language_assets import LANGUAGE_ASSET_PATHS


class LanguageImageBuildTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "generated"
        self.env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
        shutil.copytree(
            Path(settings.BASE_DIR) / "locale",
            self.root / "locale",
            ignore=shutil.ignore_patterns("*.mo"),
        )

    def invoke(
        self, *args: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - alleen eigen buildcommando en lokale testconfig.
            [sys.executable, *args],
            cwd=settings.BASE_DIR,
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_secret_free_build_worker_translation_and_hashed_static_files(self) -> None:
        for language, phrase in {
            "nl": "Goedendag",
            "en": "Hello",
            "de": "Guten Tag",
            "fr": "Bonjour",
        }.items():
            source = self.root / "locale" / language / "LC_MESSAGES/django.po"
            source.write_text(
                source.read_text() + f'\nmsgid "Imageproef"\nmsgstr "{phrase}"\n', encoding="utf-8"
            )
        result = self.invoke(
            "-m", "scripts.i18n_build", "--root", str(self.root), "--output", str(self.output)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list((self.root / "locale").rglob("*.mo"))), 8)
        self.assertEqual(len(list(self.output.rglob("*.js"))), 4)
        worker = self.invoke(
            "-c",
            (
                "import django; from django.conf import settings; "
                f"settings.configure(USE_I18N=True, LANGUAGE_CODE='nl', LOCALE_PATHS=[{str(self.root / 'locale')!r}]); "
                "django.setup(); from django.utils import translation; translation.activate('fr'); "
                "assert translation.gettext('Imageproef') == 'Bonjour'"
            ),
        )
        self.assertEqual(worker.returncode, 0, worker.stderr)
        collected = self.root / "collected"
        with override_settings(
            STATICFILES_DIRS=[self.output],
            STATIC_ROOT=collected,
            STATICFILES_FINDERS=["django.contrib.staticfiles.finders.FileSystemFinder"],
            STORAGES={
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
                }
            },
        ):
            call_command("collectstatic", interactive=False, stdout=StringIO(), verbosity=0)
        paths = json.loads((collected / "staticfiles.json").read_text())["paths"]
        for name in LANGUAGE_ASSET_PATHS.values():
            self.assertRegex(paths[name], r"^i18n/[a-z]{2}\.[a-f0-9]{12}\.js$")
            self.assertTrue((collected / paths[name]).is_file())

    def test_build_without_gettext_fails_without_static_output(self) -> None:
        result = self.invoke(
            "-m",
            "scripts.i18n_build",
            "--root",
            str(self.root),
            "--output",
            str(self.output),
            env={"PATH": ""},
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("gettext", result.stderr)
        self.assertFalse(self.output.exists())

    def test_release_settings_require_all_assets_and_register_explicit_local_input(self) -> None:
        env = {
            **self.env,
            "SECRET_KEY": "test-only-language-build-secret",
            "FIELD_ENCRYPTION_KEY": base64.urlsafe_b64encode(b"0" * 32).decode(),
            "ALLOWED_HOSTS": "localhost",
            "DATABASE_URL": "sqlite:///:memory:",
            "POSTGRES_PASSWORD": "local-test-only-language-password",
            "SENTRY_DSN": "",
            "MADEFLOW_LANGUAGE_ASSET_DIR": str(self.output),
        }
        code = "import bakery_backoffice.settings.deploy as s; assert s.LANGUAGE_ASSET_DIR in s.STATICFILES_DIRS"
        missing = self.invoke("-c", code, env=env)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Taalassets ontbreken", missing.stderr)
        for name in LANGUAGE_ASSET_PATHS.values():
            path = self.output / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("// lokale configuratieproef\n", encoding="utf-8")
        good = self.invoke("-c", code, env=env)
        self.assertEqual(good.returncode, 0, good.stderr)
        (self.output / LANGUAGE_ASSET_PATHS["fr"]).write_bytes(b"")
        empty = self.invoke("-c", code, env=env)
        self.assertNotEqual(empty.returncode, 0)
        self.assertIn("Taalassets ontbreken", empty.stderr)
