"""Backoffice-views eisen een rol, niet alleen een login.

De ``User`` is globaal over tenants: een webshopklant of medewerker van een
andere bakkerij is op elke backoffice-host "ingelogd". Een function-based view
met alleen ``@login_required`` stond daardoor open (BakteamROOD okt 2026,
BTR-2026-0022: betaalviews). Deze test maakt elke nieuwe zo'n view rood, tenzij
hij met reden in ``tests/backoffice_view_role_allowlist.json`` staat.
"""

from __future__ import annotations

import json

from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.test import TestCase

from core.mixins import role_required
from tests.architecture_checks import PROJECT_ROOT
from tests.auth_entrypoint_checks import find_login_only_function_views, gates_of

ALLOWLIST_PATH = PROJECT_ROOT / "tests" / "backoffice_view_role_allowlist.json"
BACKOFFICE_URLCONFS = ("bakery_backoffice.urls", "kassa.urls")


def _allowlist() -> list[dict[str, str]]:
    data: list[dict[str, str]] = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))["views"]
    return data


class BackofficeViewRoleTests(TestCase):
    def test_geen_backoffice_view_met_alleen_login(self) -> None:
        toegestaan = {(e["urlconf"], e["path"]) for e in _allowlist()}
        open_views = [
            f"{urlconf} {path}"
            for urlconf in BACKOFFICE_URLCONFS
            for path in find_login_only_function_views(urlconf)
            if (urlconf, path) not in toegestaan
        ]
        self.assertEqual(
            open_views,
            [],
            "Backoffice-view met alleen @login_required: voeg @role_required(...) toe "
            "(of een superuser-check), of zet hem met reden in "
            "tests/backoffice_view_role_allowlist.json.",
        )

    def test_allowlist_heeft_reden_en_bestaat_nog(self) -> None:
        bestaand = {
            (urlconf, path)
            for urlconf in BACKOFFICE_URLCONFS
            for path in find_login_only_function_views(urlconf)
        }
        for entry in _allowlist():
            # Een entry van een private app (D5b) bestaat alleen als die app geladen is.
            if entry.get("app") and not apps.is_installed(entry["app"]):
                continue
            with self.subTest(path=entry["path"]):
                self.assertTrue(entry.get("reason", "").strip())
                self.assertIn((entry["urlconf"], entry["path"]), bestaand)

    def test_role_required_wordt_herkend(self) -> None:
        """Zelftest: de helper ziet role_required in de keten (stond op een
        verkeerde wrappernaam, waardoor elke rolcheck onzichtbaar was)."""

        @login_required
        @role_required("employee")
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse()

        self.assertEqual(gates_of(view), {"login_required", "role_required"})
