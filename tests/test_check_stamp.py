"""Testslot voor releases: `scripts/check_stamp.sh` laat `make release` alleen door als de
volledige testrun op dezelfde stand van de code is geslaagd.

Achtergrond: CI staat sinds februari 2026 uit, waardoor op main elf tests ongemerkt rood stonden.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_stamp.sh"


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git en bash nodig")
class CheckStampTests(SimpleTestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self._git("init", "-q")
        self._schrijf("app.py", "x = 1\n")
        self._commit("eerste")

    def _git(self, *args: str) -> None:
        subprocess.run(  # noqa: S603
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args],  # noqa: S607
            cwd=self.repo,
            check=True,
            capture_output=True,
        )

    def _schrijf(self, pad: str, inhoud: str) -> None:
        doel = self.repo / pad
        doel.parent.mkdir(parents=True, exist_ok=True)
        doel.write_text(inhoud)

    def _commit(self, bericht: str) -> None:
        self._git("add", "-A")
        self._git("commit", "-q", "--no-verify", "-m", bericht)

    def _stamp(self, actie: str, **env: str) -> subprocess.CompletedProcess[str]:
        omgeving = {k: v for k, v in os.environ.items() if k != "FORCE"}
        return subprocess.run(  # noqa: S603
            ["bash", str(SCRIPT), actie],  # noqa: S607
            cwd=self.repo,
            capture_output=True,
            text=True,
            env={**omgeving, **env},
            check=False,
        )

    def test_zonder_stempel_weigert_de_release(self) -> None:
        resultaat = self._stamp("verify")
        self.assertEqual(resultaat.returncode, 1)
        self.assertIn("make check", resultaat.stdout)

    def test_stempel_op_dezelfde_stand_laat_door(self) -> None:
        self._stamp("write")
        self.assertEqual(self._stamp("verify").returncode, 0)

    def test_codewijziging_na_de_stempel_weigert(self) -> None:
        self._stamp("write")
        self._schrijf("app.py", "x = 2\n")
        self._commit("code")
        self.assertEqual(self._stamp("verify").returncode, 1)

    def test_alleen_docs_en_changelog_houden_de_stempel_geldig(self) -> None:
        self._stamp("write")
        self._schrijf("docs/plan.txt", "plan\n")
        self._schrijf("CHANGELOG.md", "## [1.0.1]\n")
        self._commit("docs")
        self.assertEqual(self._stamp("verify").returncode, 0)

    def test_alleen_het_versienummer_houdt_de_stempel_geldig(self) -> None:
        self._schrijf("VERSION", "1.0.0\n")
        self._schrijf("pakket/__init__.py", '__version__ = "1.0.0"\n')
        self._commit("versie")
        self._stamp("write")
        self._schrijf("VERSION", "1.1.0\n")
        self._schrijf("pakket/__init__.py", '__version__ = "1.1.0"\n')
        self._commit("release")
        self.assertEqual(self._stamp("verify").returncode, 0)

    def test_andere_wijziging_naast_de_versieregel_weigert(self) -> None:
        self._schrijf("pakket/__init__.py", '__version__ = "1.0.0"\n')
        self._commit("versie")
        self._stamp("write")
        self._schrijf("pakket/__init__.py", '__version__ = "1.1.0"\nimport os\n')
        self._commit("release met code")
        self.assertEqual(self._stamp("verify").returncode, 1)

    def test_vuile_werkmap_zet_geen_stempel(self) -> None:
        self._schrijf("app.py", "x = 3\n")
        self._stamp("write")
        self._git("checkout", "--", "app.py")
        self.assertEqual(self._stamp("verify").returncode, 1)

    def test_force_slaat_het_slot_over(self) -> None:
        self.assertEqual(self._stamp("verify", FORCE="1").returncode, 0)
