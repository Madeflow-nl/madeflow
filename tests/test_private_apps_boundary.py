"""Grensbewaking: de kern importeert de private MadeFlow-apps niet direct (D5b).

De open versie mist `landing`, `onboarding`, `platform_admin`, `platform_mail`,
`linkedin` en `demo_tour`. Een directe import vanuit de kern breekt daar bij het opstarten of bij het
verzamelen van de tests. Toegestaan zijn alleen:

- productiecode in `BEWAAKTE_BESTANDEN`: de import staat binnen een functie of `if`-blok
  en het bestand controleert `apps.is_installed("<app>")`;
- tests: de import staat binnen een functie of klasse met `@vereist_app("<app>")`.

Nieuwe koppeling nodig? Bewaak hem met `apps.is_installed` en zet het bestand met reden
hieronder, of verplaats de code naar de private app zelf.
"""

from __future__ import annotations

import ast
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

PRIVATE_APPS = frozenset(
    {"landing", "onboarding", "platform_admin", "platform_mail", "linkedin", "demo_tour"}
)

# Productiecode die een private app optioneel gebruikt, met reden.
BEWAAKTE_BESTANDEN: dict[str, str] = {
    "bakery_backoffice/urls.py": "routes van de private apps alleen als ze geladen zijn",
    "bakery_backoffice/urls_landing.py": "LinkedIn-callback en verkoopsite alleen als geladen",
    "core/templatetags/hulp_tags.py": "?-knop met filmstappen alleen als de films (landing) geladen zijn",
    "notifications/views.py": "Mailgun-afleverstatus voor het MadeFlow-postvak",
    "notifications/webhook_tracking.py": "Postmark-afleverstatus voor het MadeFlow-postvak",
    "orders/management/commands/verify_integrity.py": "integriteitstrend in platform_admin",
}

_ROOT = Path(settings.BASE_DIR)
_OVERSLAAN = {".git", ".venv", "node_modules", "audit_results", "docs", "staticfiles", "media"}


def _kernbestanden() -> list[Path]:
    bestanden = []
    for pad in _ROOT.rglob("*.py"):
        rel = pad.relative_to(_ROOT)
        if rel.parts[0] in PRIVATE_APPS or rel.parts[0] in _OVERSLAAN:
            continue
        if rel.parts[0].startswith(".") or "migrations" in rel.parts:
            continue
        bestanden.append(pad)
    return bestanden


def _is_test(rel: Path) -> bool:
    return rel.parts[0] == "tests" or rel.name.startswith("test") or "tests" in rel.parts


def _private_app(node: ast.AST) -> str | None:
    if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
        naam = node.module.split(".")[0]
    elif isinstance(node, ast.Import):
        naam = node.names[0].name.split(".")[0]
    else:
        return None
    return naam if naam in PRIVATE_APPS else None


def _vereist(decorators: list[ast.expr], app: str) -> bool:
    for dec in decorators:
        if (
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Name)
            and dec.func.id == "vereist_app"
            and dec.args
            and isinstance(dec.args[0], ast.Constant)
            and dec.args[0].value == app
        ):
            return True
    return False


def _overtredingen(pad: Path) -> list[str]:
    rel = pad.relative_to(_ROOT)
    bron = pad.read_text(encoding="utf-8")
    try:
        boom = ast.parse(bron)
    except SyntaxError:
        return []
    ouders: dict[ast.AST, ast.AST] = {}
    for ouder in ast.walk(boom):
        for kind in ast.iter_child_nodes(ouder):
            ouders[kind] = ouder
    fouten = []
    for node in ast.walk(boom):
        if not isinstance(node, ast.Import | ast.ImportFrom):
            continue
        app = _private_app(node)
        if app is None:
            continue
        keten = []
        huidig = ouders.get(node)
        while huidig is not None:
            keten.append(huidig)
            huidig = ouders.get(huidig)
        genest = not isinstance(ouders.get(node), ast.Module)
        plek = f"{rel}:{node.lineno} ({app})"
        if _is_test(rel):
            bewaakt = any(
                isinstance(o, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                and _vereist(o.decorator_list, app)
                for o in keten
            )
            if not bewaakt:
                fouten.append(f"{plek}: test zonder @vereist_app('{app}')")
        elif str(rel) not in BEWAAKTE_BESTANDEN:
            fouten.append(f"{plek}: kerncode importeert een private app")
        elif not genest or f'apps.is_installed("{app}")' not in bron:
            fouten.append(f"{plek}: import niet genest of zonder apps.is_installed-check")
    return fouten


class PrivateAppsGrensTests(SimpleTestCase):
    def test_kern_importeert_private_apps_alleen_bewaakt(self) -> None:
        fouten = [f for pad in _kernbestanden() for f in _overtredingen(pad)]
        self.assertEqual(fouten, [], "\n".join(fouten))

    def test_bewaakte_bestanden_bestaan(self) -> None:
        for rel, reden in BEWAAKTE_BESTANDEN.items():
            with self.subTest(rel=rel):
                self.assertTrue(reden.strip())
                self.assertTrue((_ROOT / rel).is_file())

    def test_detecteert_onbewaakte_import(self) -> None:
        """Zelftest: een kale import op moduleniveau wordt gevonden."""
        boom = ast.parse("from platform_admin.models import AuditTrend\n")
        self.assertEqual(_private_app(boom.body[0]), "platform_admin")
        self.assertIsNone(_private_app(ast.parse("from core.models import Tenant\n").body[0]))

    def test_settings_kent_dezelfde_private_apps(self) -> None:
        self.assertTrue(set(settings.PRIVATE_APPS) <= PRIVATE_APPS)
