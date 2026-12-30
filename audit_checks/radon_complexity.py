"""Radon cyclomatic complexity check.

Meet de complexiteit van alle functies/methodes en rapporteert
alles met grade C of hoger (complexity >= 11).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .base import Category, CheckMeta, Finding, Severity, resolve_app

meta = CheckMeta(
    id="radon_complexity",
    name="Radon Complexity",
    version="1.0",
    weight=0.5,
    category=Category.COMPLEXITY,
    description="Cyclomatic complexity analyse - rapporteert functies met grade C+",
)

# Severity per grade
_GRADE_SEVERITY: dict[str, Severity] = {
    "C": Severity.LOW,
    "D": Severity.MEDIUM,
    "E": Severity.HIGH,
    "F": Severity.CRITICAL,
}


def run(base_dir: Path, apps: list[str]) -> list[Finding]:
    """Draai Radon cyclomatic complexity analyse."""
    try:
        result = subprocess.run(  # noqa: S603
            ["radon", "cc", str(base_dir), "-s", "-n", "C", "-j"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=120,
        )
    except FileNotFoundError:
        return [
            Finding(
                check_id="radon_complexity",
                title="Radon niet geinstalleerd",
                description="radon binary niet gevonden",
                severity=Severity.INFO,
                category=Category.COMPLEXITY,
            )
        ]

    data = json.loads(result.stdout) if result.stdout else {}
    findings: list[Finding] = []

    for filepath, blocks in data.items():
        # Skip migrations, tests, venvs
        if "/migrations/" in filepath or "/venv/" in filepath:
            continue

        try:
            rel_path = str(Path(filepath).relative_to(base_dir))
        except ValueError:
            rel_path = filepath

        for block in blocks:
            rank = block.get("rank", "")
            if rank not in _GRADE_SEVERITY:
                continue

            complexity = block.get("complexity", 0)
            name = block.get("name", "")
            lineno = block.get("lineno", 0)

            findings.append(
                Finding(
                    check_id=f"radon_complexity:{rank}",
                    title=f"Complexity {rank} ({complexity}): {name}",
                    description=f"{name} heeft cyclomatic complexity {complexity} (grade {rank})",
                    severity=_GRADE_SEVERITY[rank],
                    category=Category.COMPLEXITY,
                    file=rel_path,
                    line=lineno,
                    function_name=name,
                    app=resolve_app(rel_path, apps),
                    metadata={
                        "complexity": complexity,
                        "rank": rank,
                        "type": block.get("type", ""),
                    },
                )
            )

    return findings
