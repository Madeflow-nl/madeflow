"""De scripts die een sops-env omzetten naar de app- en backup-rol (ADR-0019 Regel 7).

Draaien echt, met een nep-``sops`` die alleen doorgeeft (ontsleutelen en versleutelen = kopie).
Zo is te zien wat er in de env komt, dat een tweede keer niets wijzigt, en dat er nooit een
wachtwoord op het scherm komt.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from core.test_base import alleen_intern

ROOT = Path(__file__).resolve().parent.parent
NEP_SOPS = '#!/bin/sh\nfor a in "$@"; do f="$a"; done\ncat "$f"\n'
OUD = "postgres://postgres:eigenaar-geheim@db:5432/bakery"


@alleen_intern
class RolEnvScriptTests(SimpleTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.map = Path(tmp.name)
        bin_ = self.map / "bin"
        bin_.mkdir()
        (bin_ / "sops").write_text(NEP_SOPS)
        (bin_ / "sops").chmod(0o755)
        self.env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"}
        self.bestand = self.map / "x.env.sops"
        self.bestand.write_text(f"AAN=1\nDATABASE_URL={OUD}\n")

    def _draai(self, script: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - eigen script met vaste argumenten
            [str(ROOT / "scripts" / script), str(self.map), self.bestand.name],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def _waarden(self) -> dict[str, str]:
        regels = self.bestand.read_text().splitlines()
        return dict(r.split("=", 1) for r in regels if "=" in r)

    def test_app_dan_backup_zet_drie_urls(self) -> None:
        app = self._draai("db_rol_env_app.sh")
        backup = self._draai("db_rol_env_backup.sh")
        self.assertEqual((app.returncode, backup.returncode), (0, 0), app.stdout + backup.stdout)
        w = self._waarden()
        self.assertEqual(w["DATABASE_URL_EIGENAAR"], OUD)
        self.assertRegex(
            w["DATABASE_URL"], r"^postgres://madeflow_app:[0-9a-f]{48}@db:5432/bakery$"
        )
        self.assertRegex(
            w["DATABASE_URL_BACKUP"], r"^postgres://madeflow_backup:[0-9a-f]{48}@db:5432/bakery$"
        )
        wachtwoord = {k: w[k].split("@")[0][-48:] for k in ("DATABASE_URL", "DATABASE_URL_BACKUP")}
        self.assertNotEqual(wachtwoord["DATABASE_URL"], wachtwoord["DATABASE_URL_BACKUP"])
        self.assertEqual(w["AAN"], "1")
        uitvoer = app.stdout + app.stderr + backup.stdout + backup.stderr
        for geheim in ("eigenaar-geheim", w["DATABASE_URL"], w["DATABASE_URL_BACKUP"]):
            self.assertNotIn(geheim, uitvoer)

    def test_tweede_keer_stopt_zonder_wijziging(self) -> None:
        self._draai("db_rol_env_app.sh")
        self._draai("db_rol_env_backup.sh")
        voor = self.bestand.read_text()
        for script in ("db_rol_env_app.sh", "db_rol_env_backup.sh"):
            r = self._draai(script)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("STOP", r.stdout)
        self.assertEqual(self.bestand.read_text(), voor)

    def test_backup_zonder_app_rol_stopt(self) -> None:
        voor = self.bestand.read_text()
        r = self._draai("db_rol_env_backup.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("eerst de app-rol", r.stdout)
        self.assertEqual(self.bestand.read_text(), voor)

    def test_apenstaartje_in_oud_wachtwoord_lekt_niet_mee(self) -> None:
        self.bestand.write_text("DATABASE_URL=postgres://postgres:p@ss@db:5432/bakery\n")
        self._draai("db_rol_env_app.sh")
        self._draai("db_rol_env_backup.sh")
        w = self._waarden()
        for sleutel in ("DATABASE_URL", "DATABASE_URL_BACKUP"):
            self.assertNotIn("ss@", w[sleutel])
            self.assertRegex(w[sleutel], r"^postgres://madeflow_\w+:[0-9a-f]{48}@db:5432/bakery$")

    def test_zonder_database_url_stopt_met_melding(self) -> None:
        self.bestand.write_text("AAN=1\n")
        r = self._draai("db_rol_env_app.sh")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("STOP", r.stdout)
        self.assertEqual(self.bestand.read_text(), "AAN=1\n")
