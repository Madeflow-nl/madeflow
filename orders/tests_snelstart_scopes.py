"""Bewaker: elke aanroep naar SnelStart heeft een scope, en SCOPES is precies wat we gebruiken.

Waarom (1 dec 2026): de testtegel heeft alle scopes, dus geen proef op de testadministratie vond
dat het opzoeken van de pdf ``documenten:read`` vraagt. Deze test leest de code zelf: een nieuwe
aanroep zonder regel in ``snelstart_scopes.CALLS`` laat hem falen, en ``SCOPES`` (wat de klant
ziet) moet gelijk zijn aan de vereniging van die tabel.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from django.test import SimpleTestCase

from orders.services import snelstart_coupling
from orders.services.providers.snelstart_scopes import CALLS, required_scopes

ROOT = Path(__file__).resolve().parent  # orders/
REPO = ROOT.parent
# Elk bestand onder orders/services met "snelstart" in de naam wordt gelezen (geen vaste lijst:
# een nieuw bestand glipt er anders langs). Zonder aanroepen naar de API: geen bevinding.
NOT_SCANNED = {"snelstart_scopes.py", "snelstart_calls.py"}
# Wie SnelStart aanroept, gebruikt een van deze; staat zo'n bestand niet in de scan, dan faalt de
# test (koude blik Exact-sessie, 1 dec 2026).
SNELSTART_HELPERS = (
    "SNELSTART_API_BASE",
    "snelstart import _request_with_retry",
    "snelstart_invoices import _request",
    "snelstart_daily_revenue import _call",
)
CALL = re.compile(r'"(GET|POST|PUT|DELETE)",\s*([^,\n)]+)')
HELPER_CALL = re.compile(r"(?<!def )\b(_request|_call|_request_with_retry|_counted)\(")
FETCH_LIST = re.compile(r'_fetch_list\(\s*config,\s*headers,\s*"([A-Za-z]+)"')
GET_ALL = re.compile(r"_get_all\(\s*config,\s*([A-Z_]+)")
# Aanroepen met een variabel pad, en waar dat pad vandaan komt. "fetch_list" en "get_all" tellen
# via FETCH_LIST en GET_ALL; elke aanroep van die helpers moet dan een letterlijke naam meegeven.
DYNAMIC: dict[tuple[str, str], set[tuple[str, str]] | str] = {
    ("orders.services.providers.snelstart", "url"): {("GET", "relaties")},
    ("orders.services.accounting_snelstart_setup", 'f"{SNELSTART_API_BASE}/{endpoint}"'): (
        "fetch_list"
    ),
    ("orders.services.providers.snelstart_month_check", "path"): "get_all",
}
NOT_THE_API = {"SNELSTART_TOKEN_URL"}  # het token komt van auth.snelstart.nl, zonder scope


def scanned_files() -> list[Path]:
    return sorted(
        f for f in (ROOT / "services").rglob("*snelstart*.py") if f.name not in NOT_SCANNED
    )


def _module_name(path: Path) -> str:
    return ".".join(path.relative_to(REPO).with_suffix("").parts)


MODULES = [_module_name(f) for f in scanned_files()]


def _resource(path: str) -> str:
    path = re.sub(r"^https?://[^/]+/v2/", "", path)
    return re.split(r"[/?]", path, maxsplit=1)[0]


def _resolve(module: object, expr: str) -> str | None:
    expr = expr.strip()
    if re.fullmatch(r"[A-Z_]+", expr):
        return None if expr in NOT_THE_API else str(getattr(module, expr))
    literal = re.fullmatch(r'f?"(.*)"', expr)
    if not literal:
        return None
    text = literal.group(1).replace("{SNELSTART_API_BASE}/", "")
    head = re.match(r"\{([A-Z_]+)\}", text)
    if head:
        text = str(getattr(module, head.group(1))) + text[head.end() :]
    return None if text.startswith("{") else text


def calls_in_code() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for name in MODULES:
        module = importlib.import_module(name)
        source = Path(module.__file__ or "").read_text()
        for method, expr in CALL.findall(source):
            path = _resolve(module, expr)
            if path is not None:
                found.add((method, _resource(path)))
            elif (name, expr.strip()) in DYNAMIC:
                via = DYNAMIC[(name, expr.strip())]
                if isinstance(via, set):
                    found |= via
            elif expr.strip() not in NOT_THE_API:
                raise AssertionError(
                    f"{name}: aanroep met onbekend pad {expr!r}; zet hem in DYNAMIC"
                )
        found |= {("GET", r) for r in FETCH_LIST.findall(source)}
        found |= {("GET", _resource(str(getattr(module, c)))) for c in GET_ALL.findall(source)}
    return found


class SnelStartScopeTests(SimpleTestCase):
    def test_elke_aanroep_in_de_code_heeft_een_scope(self) -> None:
        missing = calls_in_code() - set(CALLS)
        self.assertEqual(
            missing,
            set(),
            "Aanroep naar SnelStart zonder regel in snelstart_scopes.CALLS. Lees de scope na in "
            "het ontwikkelaarsportaal; de testtegel heeft alle scopes en bewijst niets.",
        )

    def test_geen_scope_voor_een_aanroep_die_er_niet_meer_is(self) -> None:
        self.assertEqual(set(CALLS) - calls_in_code(), set())

    def test_akkoordscherm_vraagt_precies_wat_de_aanroepen_nodig_hebben(self) -> None:
        self.assertEqual(set(snelstart_coupling.SCOPES), required_scopes())

    def test_elk_bestand_dat_snelstart_aanroept_wordt_gelezen(self) -> None:
        scanned = set(scanned_files())
        outside = [
            str(f.relative_to(REPO))
            for f in (REPO / "orders").rglob("*.py")
            if "tests" not in f.name
            and f not in scanned
            and f.name not in NOT_SCANNED
            and any(h in f.read_text() for h in SNELSTART_HELPERS)
        ]
        self.assertEqual(
            outside, [], "Roept SnelStart aan maar wordt niet gelezen; noem hem *snelstart*.py"
        )

    def test_elke_aanroep_heeft_een_letterlijke_methode(self) -> None:
        for name in MODULES:
            source = Path(importlib.import_module(name).__file__ or "").read_text()
            for match in HELPER_CALL.finditer(source):
                window = source[match.end() : match.end() + 200]
                if re.match(r"\s*(config,\s*)?method,", window):
                    continue  # doorgeven binnen de helper zelf (methode komt van de aanroeper)
                self.assertRegex(window, CALL, f"{name}: aanroep zonder letterlijke methode")

    def test_helpers_krijgen_een_letterlijk_pad(self) -> None:
        for name in MODULES:
            source = Path(importlib.import_module(name).__file__ or "").read_text()
            calls = re.findall(r"(?<!def )_fetch_list\(", source)
            self.assertEqual(len(calls), len(FETCH_LIST.findall(source)), f"{name}: _fetch_list")
            calls = re.findall(r"(?<!def )_get_all\(", source)
            self.assertEqual(len(calls), len(GET_ALL.findall(source)), f"{name}: _get_all")

    def test_de_bewaker_vindt_de_bekende_aanroepen(self) -> None:
        found = calls_in_code()
        for call in [
            ("GET", "documenten"),
            ("GET", "grootboekmutaties"),
            ("GET", "verkoopfacturen"),
            ("GET", "btwtarieven"),
            ("GET", "echo"),
            ("POST", "memoriaalboekingen"),
        ]:
            self.assertIn(call, found)
