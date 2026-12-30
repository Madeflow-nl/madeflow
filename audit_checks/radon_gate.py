"""Radon-complexity gate (pre-commit): blokkeert NIEUWE of VERERGERDE grade-D+ blokken.

WAAROM deze module bestaat naast het dashboard (audit_checks/radon_complexity.py):
de oude inline `bash -c`-hook was op drie manieren kapot en trainde een
--no-verify-reflex:
  1. $0-lek - `bash -c '<script>' file1 file2` maakt file1 tot $0; `"$@"` mist het
     eerste bestand (multi-file commit -> eerste bestand ongecheckt; 1-file commit
     -> leeg `"$@"` -> radon usage-error).
  2. te ruime `grep -E "^[^ ]"` - matcht ook usage-errors en uvx' "Installed N
     packages" -> vals-rood.
  3. uvx koude cache - print "Installed N packages" op stderr bij verse resolve.

Deze gate vervangt dat door een python-module (argv-list, geen $0-diefstal),
`sys.executable -m radon ... -j` (geen uvx, geen "Installed"-ruis) en een
JSON+rank-vergelijking (geen grep). Hij is fail-closed: een radon-fout, lege/
onparseerbare output of ontbrekende baseline stopt de commit i.p.v. stil door te
laten (CLAUDE.md).

Grandfather-aanpak: `tests/radon_baseline.json` bevriest de bestaande D+-schuld
(shrink-only). Een blok faalt alleen als het NIEUW is of VERERGERD (complexer dan
de baseline). Zo blijft "grade D+ blokkeert" (docs/CONTRIBUTING.md) waar zonder de
bestaande 66 blokken in een keer te moeten refactoren.

Aanroep:
  python -m audit_checks.radon_gate <bestand.py> ...   # gate (pre-commit)
  python -m audit_checks.radon_gate --write-baseline    # baseline (her)genereren
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_BASELINE = PROJECT_ROOT / "tests" / "radon_baseline.json"
# Test-only override: laat tests een tijdelijke baseline injecteren zonder de
# productie-baseline aan te raken. Geen serverboundary - dit is een lokale
# dev-gate die de committer sowieso met --no-verify kan omzeilen.
_BASELINE_ENV = "RADON_GATE_BASELINE"

# C en lager is ok; D (>=21) is de gate-drempel, net als docs/CONTRIBUTING.md.
_OFFENDING_RANKS = frozenset({"D", "E", "F"})

# Auto-gegenereerde/externe code telt niet mee in de baseline of de live-check.
# Symmetrisch toegepast op beide paden zodat een staged migratie met D+ niet
# vals als NIEUW wordt gemeld.
_EXCLUDE_FRAGMENTS = ("/migrations/", "/node_modules/", "/.venv/", "/venv/")

_COMMENT = (
    "Grandfathered grade-D+ cyclomatic complexity (radon). SHRINK-ONLY: getallen "
    "mogen alleen DALEN en entries alleen VERDWIJNEN (na refactor). NIEUWE of "
    "VERERGERDE D+ blokken blokkeert audit_checks/radon_gate.py. Bewuste, "
    "afgesproken toename? Draai `<venv>/bin/python -m audit_checks.radon_gate "
    "--write-baseline` en commit dit bestand mee met de reden in de message. "
    "Zwaarste F-graders staan op de planning: "
    "~/madeflow-vault/infra/refactor-zwaarste-grade-f-functies.md."
)


def _baseline_path() -> Path:
    override = os.environ.get(_BASELINE_ENV)
    return Path(override) if override else _DEFAULT_BASELINE


def _normalize_rel(filepath: str) -> str:
    """Strip een leidende `./` zodat baseline- en live-sleutels overeenkomen."""
    return filepath[2:] if filepath.startswith("./") else filepath


def _is_excluded(rel: str) -> bool:
    probe = "/" + rel
    return any(fragment in probe for fragment in _EXCLUDE_FRAGMENTS)


def _block_key(rel: str, block: dict[str, Any]) -> str:
    """`rel:Klasse.methode` voor methodes, `rel:naam` voor functies/classes.

    Bewust GEEN regelnummer: dat schuift bij elke edit eronder en zou elke
    grandfathered entry steeds als NIEUW laten ogen.
    """
    name = str(block.get("name", ""))
    if block.get("type") == "method":
        classname = str(block.get("classname") or "")
        return f"{rel}:{classname}.{name}"
    return f"{rel}:{name}"


def _run_radon(paths: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Draai `radon cc -j` over de paden. Fail-closed bij fout/onparseerbaar."""
    result = subprocess.run(  # noqa: S603 - sys.executable + vaste args, geen user-injectie
        [sys.executable, "-m", "radon", "cc", *paths, "-s", "-n", "D", "-j"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        sys.stderr.write("radon-gate: radon faalde (fail-closed):\n")
        sys.stderr.write(result.stderr)
        sys.exit(1)
    stdout = result.stdout.strip()
    if not stdout:
        return {}
    try:
        data: dict[str, list[dict[str, Any]]] = json.loads(stdout)
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"radon-gate: radon-output onparseerbaar (fail-closed): {exc}\n")
        sys.exit(1)
    return data


def _iter_offending(data: dict[str, list[dict[str, Any]]]) -> Iterator[tuple[str, str, int]]:
    """Yield `(sleutel, rank, complexity)` per D+-blok buiten de excludes.

    Een file-entry die geen lijst is (radon meldt bv. een parse-error als
    `{"file": {"error": ...}}`) -> fail-closed.
    """
    for filepath, blocks in data.items():
        if not isinstance(blocks, list):
            sys.stderr.write(f"radon-gate: radon-fout voor {filepath} (fail-closed): {blocks}\n")
            sys.exit(1)
        rel = _normalize_rel(str(filepath))
        if _is_excluded(rel):
            continue
        for block in blocks:
            rank = str(block.get("rank", ""))
            if rank not in _OFFENDING_RANKS:
                continue
            yield _block_key(rel, block), rank, int(block.get("complexity", 0))


def _load_baseline() -> dict[str, int]:
    """Lees de grandfather-baseline. Ontbreekt hij -> fail-closed."""
    path = _baseline_path()
    if not path.exists():
        sys.stderr.write(
            f"radon-gate: baseline ontbreekt: {path} (fail-closed).\n"
            "Draai eenmalig: <venv>/bin/python -m audit_checks.radon_gate --write-baseline\n"
        )
        sys.exit(1)
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    baseline_raw: dict[str, Any] = raw.get("baseline", {})
    return {str(key): int(value) for key, value in baseline_raw.items()}


def _evaluate(paths: list[str], baseline: dict[str, int]) -> list[str]:
    """Vergelijk de D+-blokken met de baseline; geef de meldregels per overtreder."""
    offending: list[str] = []
    seen: set[str] = set()
    for key, rank, complexity in _iter_offending(_run_radon(paths)):
        head = f"{key} - grade {rank} ({complexity})"
        if key in seen:
            # Dubbele sleutel in 1 run = dubbelzinnig (bv. twee gelijknamige
            # top-level blokken); niet betrouwbaar te vergelijken -> fail-closed.
            offending.append(f"{head} [DUBBELE SLEUTEL]")
            continue
        seen.add(key)
        if key not in baseline:
            offending.append(f"{head} [NIEUW]")
        elif complexity > baseline[key]:
            offending.append(f"{head} [VERERGERD was {baseline[key]}]")
    return offending


def _write_baseline() -> int:
    """(Her)genereer tests/radon_baseline.json uit een whole-repo radon-scan."""
    baseline: dict[str, int] = {}
    for key, _rank, complexity in _iter_offending(_run_radon(["."])):
        baseline[key] = complexity
    payload = {"_comment": _COMMENT, "baseline": dict(sorted(baseline.items()))}
    path = _baseline_path()
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sys.stderr.write(
        f"radon-gate: baseline OVERSCHREVEN -> {path} ({len(baseline)} grade-D+ blokken)\n"
    )
    return 0


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--write-baseline":
        return _write_baseline()
    files = argv
    if not files:
        # Belt-and-suspenders: pre-commit filtert al op types: [python].
        return 0
    offending = _evaluate(files, _load_baseline())
    if not offending:
        return 0
    sys.stdout.write("radon-gate: NIEUWE of VERERGERDE grade-D+ complexiteit geblokkeerd:\n")
    for line in offending:
        sys.stdout.write(f"  {line}\n")
    sys.stdout.write(
        "\nUitwegen:\n"
        "  1. Refactor het blok onder grade D (cyclomatic < 21). Zie /commitplan refactor.\n"
        "  2. Bewuste, afgesproken toename: draai\n"
        "       <venv>/bin/python -m audit_checks.radon_gate --write-baseline\n"
        "     en commit tests/radon_baseline.json mee, met de reden in de commit-message.\n"
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
