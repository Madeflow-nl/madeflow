"""Helpers voor architecture meta-tests.

Gesplitst uit ``tests/test_architecture.py`` zodat de test-module zelf
niet boven de 400-regel default van de eigen file-size check uitkomt.
Deze module bevat alleen pure helper-functies en constants, geen test
classes. De tests zelf staan in ``tests/test_architecture.py``.

Zie dat bestand voor de volledige rationale en scope.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict


class BaselineData(TypedDict):
    """Schema voor tests/architecture_baseline.json."""

    default_max_lines: int
    default_max_lines_by_ext: dict[str, int]
    exemptions: list[str]
    worklist: list[str]


PROJECT_ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = PROJECT_ROOT / "tests" / "architecture_baseline.json"

# Directories waar source files niet worden gescand voor de size check.
# .venv en caches zijn externe code of build-artefacten. Migrations zijn
# auto-generated en kunnen legitiem lang zijn. docs/ is documentatie
# (markdown + losse HTML-mockups), staticfiles/ is collectstatic output,
# tests-browser/ is Playwright en goldens/ zijn test-fixtures.
EXCLUDED_PARTS: frozenset[str] = frozenset(
    {
        ".venv",
        ".git",
        ".claude",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "migrations",
        "staticfiles",
        "docs",
        "tests-browser",
        "goldens",
    }
)

# Extensies die de size-check scant. Python is altijd in scope; CSS/HTML/JS
# erbij sinds COMMIT_2 van PLAN_FRONTEND_GODFILES, zodat frontend-godfiles
# onder dezelfde 'netto niet groeien' regel vallen als Python (ADR-0001).
INCLUDED_EXTENSIONS: frozenset[str] = frozenset({".py", ".css", ".html", ".js"})

# Gedeelde violation-message voor de size-backstop. Zowel de Django-test
# (tests/test_architecture.py) als het pre-commit script
# (scripts/check_architecture_size.sh) gebruiken deze constant zodat hun
# uitleg niet uit elkaar loopt. De regel is bewust hard (ADR-0007).
SIZE_VIOLATION_HELP: str = (
    "Architecture violation: files overschrijden hun size-backstop.\n"
    "Splits de file in kleinere modules. De per-extensie backstop is een hard\n"
    "plafond, geen ophoogbaar getal: er is geen baseline-bump meer. De worklist\n"
    "is een bevroren legacy-set die alleen krimpt, niet uitbreidbaar voor nieuwe\n"
    "files. Alleen echt gegenereerde of vendored files horen in exemptions.\n"
    "Zie ADR-0007."
)

# DRF view base classes die een expliciete permission_classes vereisen.
# Gebaseerd op CLAUDE.md "API endpoints: expliciete permissions". Een
# class die direct van een van deze bases erft moet een class-level
# permission_classes hebben.
DRF_VIEW_BASE_CLASSES: frozenset[str] = frozenset(
    {
        "APIView",
        "GenericAPIView",
        "ViewSet",
        "GenericViewSet",
        "ModelViewSet",
        "ReadOnlyModelViewSet",
        "ListAPIView",
        "RetrieveAPIView",
        "CreateAPIView",
        "UpdateAPIView",
        "DestroyAPIView",
        "ListCreateAPIView",
        "RetrieveUpdateAPIView",
        "RetrieveDestroyAPIView",
        "RetrieveUpdateDestroyAPIView",
    }
)


def load_baseline() -> BaselineData:
    """Laad de baseline JSON."""
    with BASELINE_PATH.open(encoding="utf-8") as f:
        data: BaselineData = json.load(f)
    return data


def count_lines(path: Path) -> int:
    """Tel regels in een file. Equivalent van ``wc -l``."""
    with path.open(encoding="utf-8") as f:
        return sum(1 for _ in f)


def iter_source_files(root: Path, extensions: frozenset[str]) -> Iterator[Path]:
    """Walk ``root`` voor files met een van ``extensions``, skip caches etc."""
    for ext in extensions:
        for src_file in root.rglob(f"*{ext}"):
            try:
                parts = src_file.relative_to(root).parts
            except ValueError:
                continue
            if any(part in EXCLUDED_PARTS for part in parts):
                continue
            yield src_file


def iter_python_files(root: Path) -> Iterator[Path]:
    """Walk ``root`` voor .py files, skip caches, .venv, migrations, etc.

    Behouden als specifieke .py-iterator omdat DRF-permission-checks alleen
    Python parsen. Voor de size-check zelf gebruikt ``check_size_violations``
    ``iter_source_files`` met de bredere ``INCLUDED_EXTENSIONS``.
    """
    yield from iter_source_files(root, frozenset({".py"}))


def check_size_violations(
    root: Path,
    exemptions: set[str],
    default_max: int,
    default_max_by_ext: dict[str, int] | None = None,
) -> list[str]:
    """Return list of files die hun size-backstop overschrijden.

    Per file is het maximum ``default_max_by_ext[ext]`` als de extensie daar
    staat, anders ``default_max``. Files in ``exemptions`` worden volledig
    overgeslagen; callers unieren de worklist (bevroren legacy) in exemptions.

    Zonder ``default_max_by_ext`` (legacy callers): alle files krijgen
    ``default_max`` en alleen .py wordt gescand, identiek aan het oude gedrag.

    Pure functie, krijgt de project root mee. Maakt test-of-test mogelijk:
    roep aan met een tmp directory om de logic geisoleerd te testen.
    """
    ext_defaults = default_max_by_ext or {}
    extensions = INCLUDED_EXTENSIONS if default_max_by_ext else frozenset({".py"})
    violations: list[str] = []
    for src_file in iter_source_files(root, extensions):
        rel = src_file.relative_to(root).as_posix()
        if rel in exemptions:
            continue
        line_count = count_lines(src_file)
        max_lines = ext_defaults.get(src_file.suffix, default_max)
        if line_count > max_lines:
            violations.append(f"{rel}: {line_count} regels (max {max_lines}, default {max_lines})")
    return violations


def _has_drf_view_base(class_def: ast.ClassDef) -> bool:
    """True als een class direct erft van een DRF view base class.

    Detecteert zowel ``class X(ListAPIView)`` (ast.Name) als
    ``class X(generics.ListAPIView)`` (ast.Attribute).
    """
    for base in class_def.bases:
        if isinstance(base, ast.Name) and base.id in DRF_VIEW_BASE_CLASSES:
            return True
        if isinstance(base, ast.Attribute) and base.attr in DRF_VIEW_BASE_CLASSES:
            return True
    return False


def _has_class_level_permission_classes(class_def: ast.ClassDef) -> bool:
    """True als een class een direct ``permission_classes = ...`` assignment heeft.

    Detecteert zowel ``permission_classes = [...]`` (ast.Assign) als
    ``permission_classes: list = [...]`` (ast.AnnAssign). Niet-class-level
    assignments (binnen methodes) tellen niet.
    """
    for node in class_def.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "permission_classes":
                    return True
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "permission_classes":
                return True
    return False


def find_drf_permission_violations(root: Path) -> list[str]:
    """Find DRF view classes without an explicit permission_classes.

    Scant alle .py files (met dezelfde exclusions als de file-size check).
    Per file: AST parsen, class definities vinden, per class checken of hij
    van een DRF base erft en of hij een class-level permission_classes heeft.
    Files met syntax errors worden overgeslagen (niet onze zorg hier).
    """
    violations: list[str] = []
    for py_file in iter_python_files(root):
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            if not _has_drf_view_base(node):
                continue
            if _has_class_level_permission_classes(node):
                continue
            rel = py_file.relative_to(root).as_posix()
            violations.append(
                f"{rel}:{node.lineno} class {node.name} erft van een DRF base "
                "maar heeft geen expliciete permission_classes"
            )
    return violations


def _has_decorator(func_def: ast.FunctionDef, name: str) -> bool:
    """True als ``func_def`` een decorator ``@<name>(...)`` of ``@<name>`` heeft.

    Detecteert zowel ``@api_view(...)`` (ast.Call met ast.Name als func)
    als ``@decorators.api_view(...)`` (ast.Call met ast.Attribute als func).
    Decorators zonder argumenten ook ondersteund voor consistentie met het
    ``_has_drf_view_base`` patroon, hoewel ``@api_view`` zonder args niet
    voorkomt in DRF.
    """
    for dec in func_def.decorator_list:
        if isinstance(dec, ast.Call):
            if isinstance(dec.func, ast.Name) and dec.func.id == name:
                return True
            if isinstance(dec.func, ast.Attribute) and dec.func.attr == name:
                return True
        elif isinstance(dec, ast.Name) and dec.id == name:
            return True
        elif isinstance(dec, ast.Attribute) and dec.attr == name:
            return True
    return False


def find_drf_function_view_permission_violations(root: Path) -> list[str]:
    """Find function-based DRF views (``@api_view``) zonder ``@permission_classes``.

    Spiegel van ``find_drf_permission_violations`` maar voor function-based
    views. ADR-0001 verbiedt een globale ``DEFAULT_PERMISSION_CLASSES``, dus
    een ``@api_view``-functie zonder expliciete ``@permission_classes`` is
    impliciet ``AllowAny``. Werkt, maar verbergt de intent. Deze check
    dwingt expliciete annotatie af voor leesbaarheid.

    ``@permission_classes([AllowAny])`` of ``@permission_classes([])`` telt
    beide als expliciet. We checken alleen aanwezigheid van de decorator,
    niet de inhoud van de argumenten.
    """
    violations: list[str] = []
    for py_file in iter_python_files(root):
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            if not _has_decorator(node, "api_view"):
                continue
            if _has_decorator(node, "permission_classes"):
                continue
            rel = py_file.relative_to(root).as_posix()
            violations.append(
                f"{rel}:{node.lineno} function {node.name} heeft @api_view "
                "maar geen expliciete @permission_classes decorator"
            )
    return violations


# --- Determinisme-guardrail (COMMIT_8) -------------------------------------
# Vangnet tegen het terugsluipen van flaky tests: een weekdag afleiden van de
# LIVE klok - ``timezone.now().weekday()`` / ``date.today().weekday()`` -
# maakt een test weekdag- en middernacht-afhankelijk (de bewezen flaky-shape
# uit dit traject). Gebruik ``FrozenTimeMixin`` (vaste datum) of mock de
# tijdbron. Bewust scherp afgebakend: ALLEEN de weekdag-afleiding, niet elke
# now()/today() (dat is meestal onschuldig, en zou de halve testsuite op een
# allowlist zetten). Zie docs/CONTRIBUTING.md "### Tests".

DETERMINISM_ALLOWLIST_PATH = PROJECT_ROOT / "tests" / "determinism_allowlist.json"

# Mixins die tijd op Django-bronniveau bevriezen; een klasse die hiervan erft
# is vrijgesteld (timezone.now()/localdate() zijn dan vast).
FREEZE_MIXINS: frozenset[str] = frozenset({"FrozenTimeMixin", "ReportsTimeMixin"})

# now()/today()/localdate() = de live klok; .weekday()/.isoweekday() daarop is
# de flaky afleiding. _CLOCK_CALL_BASES vermijdt false-positives op een eigen
# ``obj.now()``. Constructors als ``date(2026, 5, 6)`` zijn geen Attribute-call.
_CLOCK_CALL_ATTRS: frozenset[str] = frozenset({"now", "today", "localdate"})
_CLOCK_CALL_BASES: frozenset[str] = frozenset({"timezone", "date", "datetime"})
_WEEKDAY_ATTRS: frozenset[str] = frozenset({"weekday", "isoweekday"})

# Tokens waaraan we een tijd-mockende ``@patch(...)`` herkennen (een gewone
# ``@patch("app.services.x")`` mockt geen tijd en stelt dus niet vrij).
_TIME_PATCH_TOKENS: frozenset[str] = frozenset(
    {"timezone", "localdate", ".now", ".today", "datetime", "time.time", "freeze"}
)


def load_determinism_allowlist() -> set[str]:
    """Laad de shrink-only allowlist met ``pad:ClassName``-entries."""
    if not DETERMINISM_ALLOWLIST_PATH.exists():
        return set()
    with DETERMINISM_ALLOWLIST_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    return set(data.get("allowlist", []))


def _is_live_clock_call(node: ast.AST) -> bool:
    """True als ``node`` een live klok-call is: ``timezone.now()``,
    ``timezone.localdate()``, ``date.today()`` of ``datetime.now()``."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in _CLOCK_CALL_ATTRS:
        return False
    base = func.value
    base_name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
    return base_name in _CLOCK_CALL_BASES


def _is_weekday_on_live_clock(node: ast.AST) -> bool:
    """True als ``node`` een ``<klok>.weekday()``/``.isoweekday()`` is waarbij
    ``<klok>`` een live now()/today()-call is (bv. ``date.today().weekday()``)."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in _WEEKDAY_ATTRS:
        return False
    return _is_live_clock_call(func.value)


def _class_inherits_freeze_mixin(class_def: ast.ClassDef) -> bool:
    """True als de klasse direct van een freeze-mixin erft."""
    for base in class_def.bases:
        name = base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")
        if name in FREEZE_MIXINS:
            return True
    return False


def _decorator_mocks_time(dec: ast.expr) -> bool:
    """True als een decorator de tijd mockt: ``@freeze_time``/``@freeze``, of een
    ``@patch(...)`` waarvan een string-argument naar een tijdbron wijst."""
    target = dec.func if isinstance(dec, ast.Call) else dec
    name = target.id if isinstance(target, ast.Name) else getattr(target, "attr", "")
    if name in {"freeze_time", "freeze"}:
        return True
    if isinstance(dec, ast.Call):
        for arg in dec.args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                if any(tok in arg.value for tok in _TIME_PATCH_TOKENS):
                    return True
    return False


def _node_mocks_time(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True als een class/method een tijd-mockende decorator heeft."""
    return any(_decorator_mocks_time(dec) for dec in node.decorator_list)


def _first_weekday_clock_line(class_def: ast.ClassDef) -> int | None:
    """Regelnummer van de eerste weekdag-op-live-klok-afleiding in de klasse;
    None als er geen is. Methodes met een eigen tijd-mock-decorator overslaan.
    """
    for stmt in class_def.body:
        if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and _node_mocks_time(stmt):
            continue
        for sub in ast.walk(stmt):
            if _is_weekday_on_live_clock(sub):
                return getattr(sub, "lineno", class_def.lineno)
    return None


def _iter_test_files(root: Path) -> Iterator[Path]:
    """Walk test-bestanden: naam begint met ``test`` of staat onder ``tests/``."""
    for py_file in iter_python_files(root):
        parts = py_file.relative_to(root).parts
        if py_file.name.startswith("test") or "tests" in parts:
            yield py_file


def find_weekday_dependent_clock_in_tests(root: Path, allowlist: set[str]) -> list[str]:
    """Find TestCase-klassen die een weekdag afleiden van de live klok
    (``now()/today().weekday()``) zonder freeze-mixin/tijd-mock, en niet op de
    allowlist. Dit is de bewezen-flaky weekdag-afhankelijkheid uit het flaky-
    tests-traject. Hoog-signaal: alleen de weekdag-afleiding, niet elke
    now()/today(). Allowlist = ``pad:ClassName`` (shrink-only).
    """
    violations: list[str] = []
    for py_file in _iter_test_files(root):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        rel = py_file.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            if _class_inherits_freeze_mixin(node) or _node_mocks_time(node):
                continue
            key = f"{rel}:{node.name}"
            if key in allowlist:
                continue
            line = _first_weekday_clock_line(node)
            if line is not None:
                violations.append(
                    f"{key} (regel {line}): weekdag afgeleid van de live klok "
                    "(now()/today().weekday()); gebruik FrozenTimeMixin of mock de tijd"
                )
    return violations


# create_order(...)-callers met een ECHTE klant moeten `account` meegeven, anders
# valt de per-klant korting stilletjes weg (zie features/per-klant-korting.md).
# De synthetische toonbankverkoop (counter-klant) is uitgezonderd; bewuste
# account-loze echte-klant-calls staan met aantal in deze allow-map.
CREATE_ORDER_ACCOUNTLESS_ALLOWED: dict[str, int] = {
    # Mollie-verbindingstest: wegwerp 1-cent-order, korting niet relevant.
    "payments/views.py": 1,
    # Demo/seed-data: management-commando, geen klant-facing flow.
    "production/management/commands/seed_production_data.py": 1,
    # De twee doorgeef-calls in `create_order_with_capacity_override`: die krijgen
    # alles (incl. `account`) via `**create_kwargs` van hun caller, en die caller
    # wordt zelf door deze guard gecontroleerd (de wrapper staat in GUARDED_NAMES).
    "orders/services/order_create.py": 2,
    # Interne bestelling voor een eigen verkooppunt: systeemklant zonder account, alle
    # regels op prijs 0 (zie docs/features/eigen-verkooppunten.md); korting speelt niet.
    "orders/services/interne_bestelling.py": 1,
}

# Functies die de account-wiring moeten doorgeven. Naast `create_order` zelf ook
# de wrapper die 'm doorgeeft: zonder die tweede naam zou een caller die op de
# wrapper overstapt stilletjes buiten de guard vallen.
CREATE_ORDER_GUARDED_NAMES = frozenset(
    {
        "create_order",
        "create_order_with_capacity_override",
        # De herhaal-generator maakt zijn bestelling via deze wrapper (hij probeert
        # eerst met de eenmalige extra's erbij). Zonder deze naam zou de wiring van
        # de per-klant korting daar ongemerkt kunnen wegvallen.
        "_create_order_desnoods_zonder_extras",
    }
)


def _is_counter_customer_call(value: ast.expr) -> bool:
    """True als de waarde een ``get_or_create_counter_customer(...)``-call is."""
    if not isinstance(value, ast.Call):
        return False
    func = value.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    return name == "get_or_create_counter_customer"


def find_create_order_without_account(root: Path) -> list[str]:
    """Find order-create-calls met een echte klant maar zonder ``account``.

    Gecontroleerd worden ``create_order`` en de wrapper die 'm doorgeeft
    (``CREATE_ORDER_GUARDED_NAMES``). Een caller die ``account`` weglaat verliest
    de per-klant korting. De synthetische toonbankverkoop
    (``customer=get_or_create_counter_customer(...)``) is geen offender.
    Test-bestanden worden overgeslagen (die maken bewust kale orders).
    Return ``pad:regel`` per kale call.
    """
    offenders: list[str] = []
    for py_file in iter_python_files(root):
        parts = py_file.relative_to(root).parts
        if py_file.name.startswith("test") or "tests" in parts:
            continue
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (SyntaxError, UnicodeDecodeError, OSError):
            continue
        rel = py_file.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in CREATE_ORDER_GUARDED_NAMES:
                continue
            kwargs = {kw.arg: kw.value for kw in node.keywords if kw.arg}
            if "account" in kwargs:
                continue
            customer = kwargs.get("customer")
            if customer is not None and _is_counter_customer_call(customer):
                continue
            offenders.append(f"{rel}:{node.lineno}")
    return offenders
