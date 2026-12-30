"""Bewaker tegen tests met een datumvenster uit de echte klok (ADR-0009).

Een test die een datum afleidt als "vandaag plus of min een aantal dagen" op de echte klok
hangt af van de dag waarop hij draait: "morgen" valt op zondag in de volgende week, de
eerste van de maand ligt elke maand ergens anders. Zo'n test is op de meeste dagen groen en
blokkeert dan ineens een release (22 november 2026: ``kassa/tests_services_korting_afhalen``
faalde alleen op zondag).

De regel: een test die met datums rekent zet de klok vast (``FrozenTimeMixin`` of een
tijd-mock). Bestaande overtreders staan op een lijst die alleen mag krimpen.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from tests.architecture_checks import (
    DETERMINISM_ALLOWLIST_PATH,
    _class_inherits_freeze_mixin,
    _is_live_clock_call,
    _iter_test_files,
    _node_mocks_time,
)

# Datum-niveau: ``timezone.localdate()``, ``date.today()``, en ``<klok>.date()`` op een
# live ``now()``. Een ``timezone.now()`` zonder ``.date()`` is een tijdstip, geen datum, en
# valt hier bewust buiten (een betaling "twee uur oud" maken hangt niet aan de kalender).
_DATE_CLOCK_ATTRS = frozenset({"today", "localdate"})


def load_datumvenster_allowlist() -> set[str]:
    """Laad de lijst met bestaande overtreders (``pad:ClassName``); mag alleen krimpen."""
    if not DETERMINISM_ALLOWLIST_PATH.exists():
        return set()
    with DETERMINISM_ALLOWLIST_PATH.open(encoding="utf-8") as f:
        return set(json.load(f).get("datumvenster_allowlist", []))


def _is_live_date(node: ast.AST) -> bool:
    """True voor een datum uit de echte klok."""
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr in _DATE_CLOCK_ATTRS:
        return _is_live_clock_call(node)
    # timezone.now().date() / timezone.localtime().date()
    return (
        func.attr == "date"
        and isinstance(func.value, ast.Call)
        and (
            _is_live_clock_call(func.value)
            or (isinstance(func.value.func, ast.Attribute) and func.value.func.attr == "localtime")
        )
    )


def _target_key(target: ast.expr) -> str | None:
    """``naam`` voor een lokale variabele, ``self.naam`` voor een attribuut."""
    if isinstance(target, ast.Name):
        return target.id
    if (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
    ):
        return f"self.{target.attr}"
    return None


def _uses_timedelta(node: ast.AST) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            func = sub.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name in {"timedelta", "relativedelta"}:
                return True
    return False


def _first_date_window_line(class_def: ast.ClassDef) -> int | None:
    """Regel van de eerste ``<datum uit de echte klok> +/- timedelta`` in de klasse.

    Volgt ook de tussenstap ``vandaag = timezone.localdate()`` gevolgd door
    ``vandaag + timedelta(days=1)``. Methodes met een eigen tijd-mock tellen niet mee.
    """
    methods = [
        stmt
        for stmt in class_def.body
        if not (isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef) and _node_mocks_time(stmt))
    ]
    live_names: set[str] = set()
    for stmt in methods:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.Assign) and _is_live_date(sub.value):
                live_names.update(k for k in map(_target_key, sub.targets) if k)

    def is_live(node: ast.AST) -> bool:
        return _is_live_date(node) or (
            isinstance(node, ast.Name | ast.Attribute) and _target_key(node) in live_names
        )

    for stmt in methods:
        for sub in ast.walk(stmt):
            if not (isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Add | ast.Sub)):
                continue
            if (is_live(sub.left) and _uses_timedelta(sub.right)) or (
                is_live(sub.right) and _uses_timedelta(sub.left)
            ):
                return getattr(sub, "lineno", class_def.lineno)
    return None


def find_relative_date_window_in_tests(root: Path, allowlist: set[str]) -> list[str]:
    """Vind testklassen die een datumvenster uit de echte klok afleiden zonder vaste klok."""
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
            line = _first_date_window_line(node)
            if line is not None:
                violations.append(
                    f"{key} (regel {line}): datum afgeleid van de echte klok plus of min een "
                    "aantal dagen; zet de klok vast met FrozenTimeMixin of een tijd-mock"
                )
    return violations
