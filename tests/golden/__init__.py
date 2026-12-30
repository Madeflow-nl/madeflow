"""Golden file test helper voor MadeFlow.

Een golden file legt de verwachte output van een berekening vast als
JSON-snapshot. Bij elke volgende test-run wordt de actuele output strikt
vergeleken met de opgeslagen fixture. Gebruikt om regressies in kritieke
berekeningen (order-totaal, recipes calc) op te vangen tijdens Tier 2/3
refactors waar het gedrag 1:1 identiek moet blijven aan productie.

Zie ``tests/golden/README.md`` voor gebruikersdocumentatie en
``docs/plans/PLAN_REBUILD_UITVOERING.md`` Tier 1.7 voor de motivatie.
"""

from __future__ import annotations

import json
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).parent / "fixtures"
UPDATE_ENV_VAR = "GOLDEN_UPDATE"

__all__ = ["assert_golden"]


def assert_golden(name: str, actual: Any) -> None:
    """Vergelijk ``actual`` met de golden fixture ``<name>.json``.

    - Als ``GOLDEN_UPDATE=1`` gezet is, schrijft de helper de actuele
      waarde naar de fixture en return (update-modus).
    - Als de fixture niet bestaat, raise ``AssertionError`` met
      instructies om ``GOLDEN_UPDATE=1`` te draaien.
    - Anders: strikte JSON-vergelijking, raise ``AssertionError`` met
      een leesbare diff bij mismatch.

    ``actual`` mag een ``dict``, ``list``, of primitieve bevatten.
    ``Decimal`` waarden worden automatisch als string geserialiseerd
    om precisie te bewaren (floats zijn onbetrouwbaar voor financiele
    waarden).
    """
    FIXTURES_DIR.mkdir(exist_ok=True)
    fixture_path = FIXTURES_DIR / f"{name}.json"

    normalized = _normalize(actual)
    actual_serialized = _dump(normalized)

    update_mode = os.environ.get(UPDATE_ENV_VAR) == "1"

    if update_mode:
        fixture_path.write_text(actual_serialized, encoding="utf-8")
        return

    if not fixture_path.exists():
        raise AssertionError(
            f"Golden fixture '{name}' bestaat niet op {fixture_path}.\n"
            f"Genereer met: {UPDATE_ENV_VAR}=1 python manage.py test tests.golden\n"
            f"Daarna: inspecteer de gegenereerde JSON en commit 'm."
        )

    expected_serialized = fixture_path.read_text(encoding="utf-8")

    if actual_serialized == expected_serialized:
        return

    expected = json.loads(expected_serialized)
    actual_parsed = json.loads(actual_serialized)
    diff_lines = _diff_recursive("", expected, actual_parsed)
    diff_text = (
        "\n".join(diff_lines) if diff_lines else "(geen velden-diff, vermoedelijk whitespace)"
    )
    raise AssertionError(
        f"Golden mismatch voor '{name}':\n{diff_text}\n\n"
        f"Als de nieuwe output correct is, update met:\n"
        f"  {UPDATE_ENV_VAR}=1 python manage.py test tests.golden"
    )


def _normalize(value: Any) -> Any:
    """Recursief Decimals -> str, dicts en lists recurseren."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_normalize(v) for v in value]
    return value


def _dump(data: Any) -> str:
    """Stabiele JSON serialisatie: sort_keys voor dicts, indent 2, trailing newline."""
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _diff_recursive(path: str, expected: Any, actual: Any) -> list[str]:
    """Platte lijst van leesbare diff-regels tussen expected en actual."""
    location = path or "<root>"

    if type(expected) is not type(actual):
        return [
            f"  {location}: type mismatch " f"{type(expected).__name__} != {type(actual).__name__}"
        ]

    if isinstance(expected, dict):
        lines: list[str] = []
        all_keys = sorted(set(expected) | set(actual))
        for key in all_keys:
            sub_path = f"{path}.{key}" if path else key
            if key not in expected:
                lines.append(f"  {sub_path}: toegevoegd = {actual[key]!r}")
            elif key not in actual:
                lines.append(f"  {sub_path}: verwijderd (was {expected[key]!r})")
            else:
                lines.extend(_diff_recursive(sub_path, expected[key], actual[key]))
        return lines

    if isinstance(expected, list):
        lines = []
        if len(expected) != len(actual):
            lines.append(f"  {location}: lengte {len(expected)} != {len(actual)}")
        for i, (exp_item, act_item) in enumerate(zip(expected, actual, strict=False)):
            lines.extend(_diff_recursive(f"{path}[{i}]", exp_item, act_item))
        return lines

    if expected != actual:
        return [f"  {location}: {expected!r} != {actual!r}"]

    return []
