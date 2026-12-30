"""Tests voor de radon-complexity gate (audit_checks/radon_gate.py).

SimpleTestCase (geen DB): de gate is een subprocess dat radon aanroept. Elke test
draait `python -m audit_checks.radon_gate` met een TIJDELIJKE baseline (via de
RADON_GATE_BASELINE-env), los van de productie-baseline tests/radon_baseline.json.

De gecontroleerde fixture-complexiteit ontstaat uit N `if`-takken
(cyclomatic = 1 + N): N=21 -> 22 (grade D), N=2 -> 3 (grade A, onder de drempel).
De exacte sleutel + complexity worden uit de NIEUW-melding geparset, zodat de
test niet afhangt van hoe radon een pad echo't.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

REPO_ROOT = Path(__file__).resolve().parent.parent
_OFFENDER = re.compile(r"^\s*(.+?) - grade ([DEF]) \((\d+)\) \[(NIEUW|VERERGERD[^\]]*)\]", re.M)


def _func_source(name: str, n_ifs: int) -> str:
    """Een functie met cyclomatic complexity 1 + n_ifs."""
    lines = [f"def {name}(value):"]
    for i in range(n_ifs):
        lines.append(f"    if value == {i}:")
        lines.append(f"        value += {i}")
    lines.append("    return value")
    return "\n".join(lines) + "\n"


class RadonGateTests(SimpleTestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="radon_gate_"))
        self.addCleanup(self._cleanup)

    def _cleanup(self) -> None:
        for child in self.tmp.glob("*"):
            child.unlink()
        self.tmp.rmdir()

    def _write_baseline(self, mapping: dict[str, int]) -> Path:
        path = self.tmp / "baseline.json"
        path.write_text(json.dumps({"_comment": "test", "baseline": mapping}), encoding="utf-8")
        return path

    def _run(self, files: list[Path], baseline: Path) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, RADON_GATE_BASELINE=str(baseline))
        return subprocess.run(  # noqa: S603 - sys.executable + vaste args, geen user-injectie
            [sys.executable, "-m", "audit_checks.radon_gate", *(str(f) for f in files)],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _first_offender(self, fixture: Path) -> tuple[str, int]:
        """Draai met lege baseline -> NIEUW; geef (sleutel, complexity) uit de melding."""
        result = self._run([fixture], self._write_baseline({}))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        match = _OFFENDER.search(result.stdout)
        self.assertIsNotNone(match, f"geen offender-regel in:\n{result.stdout}")
        assert match is not None  # mypy
        return match.group(1), int(match.group(3))

    def test_schone_fixture_exit_0(self) -> None:
        fixture = self.tmp / "clean.py"
        fixture.write_text(_func_source("simple", 2))
        result = self._run([fixture], self._write_baseline({}))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_nieuw_grade_d_blok_exit_1(self) -> None:
        fixture = self.tmp / "new_d.py"
        fixture.write_text(_func_source("worker", 21))
        result = self._run([fixture], self._write_baseline({}))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("[NIEUW]", result.stdout)

    def test_een_bestand_schoon_geen_usage_error(self) -> None:
        """Regressie voor het $0-lek: precies 1 bestand -> draait normaal, exit 0."""
        fixture = self.tmp / "single.py"
        fixture.write_text(_func_source("only", 2))
        result = self._run([fixture], self._write_baseline({}))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Usage", result.stderr)
        self.assertNotIn("usage", result.stderr)

    def test_grandfathered_blok_exit_0(self) -> None:
        """In de baseline met gelijke complexity -> grandfathered -> ok."""
        fixture = self.tmp / "grandfathered.py"
        fixture.write_text(_func_source("legacy", 21))
        key, complexity = self._first_offender(fixture)
        result = self._run([fixture], self._write_baseline({key: complexity}))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_verergerd_blok_exit_1(self) -> None:
        """In de baseline maar complexer geworden -> VERERGERD -> fail."""
        fixture = self.tmp / "worse.py"
        fixture.write_text(_func_source("growing", 21))
        key, complexity = self._first_offender(fixture)
        result = self._run([fixture], self._write_baseline({key: complexity - 1}))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("VERERGERD", result.stdout)
