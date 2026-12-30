"""Restorescripts schrijven nooit per ongeluk naar de app-database (BakteamROOD okt 2026, B6).

Draait de echte bash-scripts met een tijdelijke ``.env`` en een nep-``pg_restore``/
``psql``/``age`` op het PATH: geen database nodig. Borgt: doel verplicht, weigeren als
het doel de app-database is (ook met ander wachtwoord of extra opties), nooit het
wachtwoord in de uitvoer, en de stop-bij-eerste-fout-vlaggen.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent
DB_RESTORE = ROOT / "scripts" / "db_restore"
CRON_RESTORE = ROOT / "scripts" / "restore_cron_dump.sh"
# restore_cron_dump.sh hoort bij het eigen serverbeheer en staat niet in elke checkout.
# In de interne checkout (herkenbaar aan deploy/madeflow.mk) moet het er wel zijn: daar telt
# "per ongeluk weg" als fout en niet als open versie.
INTERN = (ROOT / "deploy" / "madeflow.mk").is_file()
SCRIPTS = tuple(script for script in (DB_RESTORE, CRON_RESTORE) if INTERN or script.is_file())
APP_URL = "postgres://app:appgeheim@db:5432/bakery"
# De neptool leest eerst zijn invoer leeg. restore_cron_dump.sh rijgt drie tools aan elkaar
# (age | gunzip | psql) onder pipefail; een neptool die stopt zonder te lezen laat de tool
# ervoor op een dichte pijp schrijven (SIGPIPE, exitcode 141) en de test faalde dan af en toe.
FAKE_TOOL = "#!/bin/sh\ncat >/dev/null\necho nep-tool-aangeroepen\nexit 0\n"


class RestoreScriptTests(SimpleTestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        tmp = Path(self.tmp.name)
        self.env_file = tmp / ".env"
        self.env_file.write_text(f"DATABASE_URL={APP_URL}\n")
        self.dump = tmp / "dump.sql.gz.age"
        self.dump.write_bytes(b"x")
        self.key = tmp / "keys.txt"
        self.key.write_text("AGE-SECRET-KEY-nep\n")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        for tool in ("pg_restore", "psql", "age", "gunzip"):
            path = bin_dir / tool
            path.write_text(FAKE_TOOL)
            path.chmod(0o755)
        self.path = f"{bin_dir}:/usr/bin:/bin"

    def _run(self, script: Path, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": self.path,
            "ENV_FILE": str(self.env_file),
            "AGE_KEY": str(self.key),
            "HOME": self.tmp.name,
        }
        # Vaste repo-scripts met testargumenten, geen invoer van buiten.
        return subprocess.run(  # noqa: S603
            ["/bin/bash", str(script), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            stdin=subprocess.DEVNULL,  # de eerste neptool leest zijn invoer leeg
        )

    def test_doel_verplicht(self) -> None:
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                result = self._run(script, str(self.dump))
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("nep-tool-aangeroepen", result.stdout)

    def test_app_database_als_doel_geweigerd(self) -> None:
        varianten = (
            APP_URL,
            "postgres://ander:anderwachtwoord@db:5432/bakery",
            "postgresql://app:appgeheim@db/bakery?sslmode=disable",
        )
        for script in SCRIPTS:
            for target in varianten:
                with self.subTest(script=script.name, target=target):
                    result = self._run(script, str(self.dump), target)
                    self.assertEqual(result.returncode, 3, result.stderr)
                    self.assertNotIn("nep-tool-aangeroepen", result.stdout)
                    self.assertNotIn("geheim", result.stdout + result.stderr)

    def test_zonder_env_file_alleen_wegwerpnaam(self) -> None:
        # Op de servers staat geen platte .env (SOPS); de vangrail mag dan niet stil uit.
        self.env_file.unlink()
        for script in SCRIPTS:
            for target in (
                "postgres://app:appgeheim@localhost:5432/bakery_feature",
                "postgres://app:appgeheim@172.18.0.2/bakery",
            ):
                with self.subTest(script=script.name, target=target):
                    result = self._run(script, str(self.dump), target)
                    self.assertEqual(result.returncode, 3, result.stderr)
                    self.assertNotIn("nep-tool-aangeroepen", result.stdout)
            with self.subTest(script=script.name, target="drill"):
                result = self._run(
                    script, str(self.dump), "postgres://d:x@localhost/drill_restore_20261023"
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_wegwerpdoel_gaat_door_zonder_wachtwoord_in_uitvoer(self) -> None:
        target = "postgres://drill:drillgeheim@db:5432/restore_drill"
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                result = self._run(script, str(self.dump), target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("nep-tool-aangeroepen", result.stdout)
                self.assertIn("db:5432/restore_drill", result.stdout)
                self.assertNotIn("geheim", result.stdout + result.stderr)

    def test_geen_url_als_doel_geweigerd(self) -> None:
        result = self._run(DB_RESTORE, str(self.dump), "bakery")
        self.assertEqual(result.returncode, 2)

    def test_stoppen_bij_eerste_fout(self) -> None:
        self.assertIn("--exit-on-error", DB_RESTORE.read_text())
        if INTERN or CRON_RESTORE.is_file():
            self.assertIn("ON_ERROR_STOP=1", CRON_RESTORE.read_text())

    def test_scripts_uitvoerbaar(self) -> None:
        for script in SCRIPTS:
            self.assertTrue(os.access(script, os.X_OK), script)
