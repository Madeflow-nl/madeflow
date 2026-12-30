"""Bewaker: elke aanroep naar Exact heeft een recht, en de aanvraag in het App Center klopt.

Waarom (1 dec 2026, les van de SnelStart-certificering): de testapp heeft alle rechten, dus geen
proef vindt een aanroep die buiten de aangevraagde rechten valt. Deze test leest de code zelf. Hij
zoekt de bestanden niet uit een vaste lijst maar uit de code (alles onder ``orders/`` dat Exact
aanroept), zodat een nieuw bestand niet ongemerkt buiten de bewaking valt.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from django.test import SimpleTestCase

from orders.services.providers import exact_scopes
from orders.services.providers.exact_scopes import CALLS, MANAGE, READ, REQUESTED, required_levels

ROOT = Path(__file__).resolve().parents[1]
ORDERS = ROOT / "orders"
# Een Exact-resource: kleine letters, schuine streep, dan een of twee woorden met hoofdletter.
RESOURCE = re.compile(r"""["'/{]([a-z]+/[A-Z][A-Za-z]+(?:/[A-Z][A-Za-z]+)?)""")
WRITE = re.compile(r"""client\.(post|put|delete)\(\s*config,\s*([^,\n)]+)""")
TALKS_TO_EXACT = re.compile(r"exact_client|EXACT_API_BASE")
NOT_THE_API = {"exact_scopes.py"}  # deze tabel zelf


def exact_modules() -> list[Path]:
    """Elk bronbestand onder orders/ dat Exact aanroept (geen tests, geen migraties)."""
    found = []
    for path in sorted(ORDERS.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if "/migrations/" in rel or path.name.startswith("tests") or path.name in NOT_THE_API:
            continue
        if TALKS_TO_EXACT.search(path.read_text()):
            found.append(path)
    return found


NOT_A_RESOURCE = {"docs"}  # links naar de documentatie van Exact in docstrings


def resources_in_code() -> set[str]:
    return {
        r
        for path in exact_modules()
        for r in RESOURCE.findall(path.read_text())
        if r.split("/")[0] not in NOT_A_RESOURCE
    }


def _module(path: Path) -> object:
    return importlib.import_module(
        path.relative_to(ROOT).with_suffix("").as_posix().replace("/", ".")
    )


def _fill_constants(module: object, expr: str) -> str:
    """Vul {CONSTANTE} in een f-string met de waarde uit de module."""

    def value(match: re.Match[str]) -> str:
        return str(getattr(module, match.group(1)))

    return re.sub(r"\{([A-Z_]+)\}", value, expr)


def writes_in_code() -> set[tuple[str, str]]:
    """(methode, resource) voor elke schrijvende aanroep via de client."""
    found: set[tuple[str, str]] = set()
    for path in exact_modules():
        source = path.read_text()
        for method, expr in WRITE.findall(source):
            expr = expr.strip()
            if re.fullmatch(r"[A-Za-z_.]+", expr):
                target = _module(path)
                for part in expr.split("."):
                    target = getattr(target, part)
                text = str(target)
            else:
                text = _fill_constants(_module(path), expr)
            hits = RESOURCE.findall(f'"{text}') or RESOURCE.findall(text)
            if not hits:
                raise AssertionError(f"{path.name}: schrijvende aanroep met onbekend pad {expr!r}")
            found.add((method.upper(), hits[0]))
    return found


class ExactScopeTests(SimpleTestCase):
    def test_de_bewaker_vindt_de_bestanden_die_exact_aanroepen(self) -> None:
        names = {p.name for p in exact_modules()}
        for name in [
            "exact_invoices.py",
            "exact_documents.py",
            "exact_paid.py",
            "accounting_oauth.py",
        ]:
            self.assertIn(name, names)

    def test_elke_resource_in_de_code_heeft_een_recht(self) -> None:
        self.assertEqual(
            resources_in_code() - set(CALLS),
            set(),
            "Aanroep naar Exact zonder regel in exact_scopes.CALLS. Lees de scope na in de "
            "REST-referentie van Exact; de testapp heeft alle rechten en bewijst niets.",
        )

    def test_geen_regel_voor_een_resource_die_er_niet_meer_is(self) -> None:
        self.assertEqual(set(CALLS) - resources_in_code(), set())

    def test_elke_schrijvende_aanroep_staat_met_zijn_methode_in_de_tabel(self) -> None:
        for method, resource in writes_in_code():
            self.assertIn(method, CALLS[resource][1], f"{method} {resource}")

    def test_aanvraag_is_precies_wat_de_aanroepen_nodig_hebben(self) -> None:
        self.assertEqual(REQUESTED, required_levels())

    def test_lezen_is_genoeg_waar_alleen_gelezen_wordt(self) -> None:
        self.assertEqual(REQUESTED["organization/administration"], READ)
        self.assertEqual(REQUESTED["financial/receivables"], READ)
        self.assertEqual(REQUESTED["organization/documents"], MANAGE)

    def test_tabelmodule_bevat_geen_aanroepen(self) -> None:
        self.assertNotIn("exact_client", Path(exact_scopes.__file__ or "").read_text())
