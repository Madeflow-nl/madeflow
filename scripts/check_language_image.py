"""Offline imageproef als appuser, zonder web-entrypoint, database of secrets."""

from __future__ import annotations

import gettext
import json
import os
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command
from django.utils import translation

from core.language_assets import GENERATED_LANGUAGE_ASSET_DIR, LANGUAGE_ASSET_PATHS
from core.language_policy import SUPPORTED_LANGUAGES


def main() -> None:
    if os.geteuid() == 0:
        raise SystemExit("Imageproef moet als appuser draaien")
    root = Path(__file__).resolve().parents[1]
    assets = GENERATED_LANGUAGE_ASSET_DIR
    assert not os.access(assets, os.W_OK), "Buildmap mag geen runtime-schrijfrecht nodig hebben"
    for language in SUPPORTED_LANGUAGES:
        for domain in ("django", "djangojs"):
            with (root / "locale" / language / "LC_MESSAGES" / f"{domain}.mo").open("rb") as handle:
                assert gettext.GNUTranslations(handle).info()["language"] == language
        assert (assets / LANGUAGE_ASSET_PATHS[language]).read_bytes()
    with TemporaryDirectory() as temporary:
        settings.configure(
            USE_I18N=True,
            LANGUAGE_CODE="nl",
            LOCALE_PATHS=[root / "locale"],
            INSTALLED_APPS=["django.contrib.staticfiles"],
            STATICFILES_DIRS=[assets],
            STATIC_ROOT=temporary,
            STATIC_URL="/static/",
            STORAGES={
                "staticfiles": {
                    "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"
                }
            },
        )
        django.setup()
        with translation.override("fr"):
            assert translation.gettext("Yes") == "Oui"  # Loaderproef, geen claim over appcopy.
        call_command("collectstatic", interactive=False, stdout=StringIO(), verbosity=0)
        paths = json.loads((Path(temporary) / "staticfiles.json").read_text())["paths"]
        for name in LANGUAGE_ASSET_PATHS.values():
            assert paths[name] != name
            assert (Path(temporary) / paths[name]).is_file()
    print(
        "PASS: appuser leest 8 catalogi en 4 assets; FR-loader en gehashte staticfiles werken offline"
    )


if __name__ == "__main__":
    main()
