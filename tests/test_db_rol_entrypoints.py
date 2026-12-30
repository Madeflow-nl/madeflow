"""Alleen de migrate-service kent de eigenaarsrol (ADR-0019 Regel 7).

De entrypoints draaien hier echt, met nep-``python``, ``celery`` en ``gunicorn`` die hun aanroep
en omgeving vastleggen. De compose-test leest ``docker-compose.prod.yml``: web, worker en cron
krijgen de eigenaars-variabelen leeg mee, zodat ook processen die docker zelf in de container
start (healthcheck, ``compose exec``) ze niet hebben.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

import yaml
from django.test import SimpleTestCase

from core.test_base import alleen_intern

ROOT = Path(__file__).resolve().parent.parent
GEHEIM = {
    "POSTGRES_USER": "eigenaar",
    "POSTGRES_PASSWORD": "eigenaar-geheim",
    "DATABASE_URL": "postgres://madeflow_app:app@db/x",
}
ROL = {
    "DATABASE_URL_EIGENAAR": "postgres://eigenaar:eigenaar-geheim@db/x",
    "DATABASE_URL_BACKUP": "postgres://madeflow_backup:b@db/x",
}
EIGENAAR_VARS = ("POSTGRES_PASSWORD", "POSTGRES_USER", "DATABASE_URL_EIGENAAR")
NEP = (
    "#!/bin/sh\n"
    'echo "$(basename $0) $* | DATABASE_URL=$DATABASE_URL APP=${DATABASE_URL_APP:-}" >> "$UIT.log"\n'
    'env | sort > "$UIT.$(basename $0)"\n'
)


class EntrypointTests(SimpleTestCase):
    def _draai(self, script: str, env: dict[str, str]) -> tuple[Path, str]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bin_dir = Path(tmp.name)
        for naam in ("python", "gunicorn", "celery"):
            pad = bin_dir / naam
            pad.write_text(NEP)
            pad.chmod(0o700)
        uit = bin_dir / "uit"
        result = subprocess.run(  # noqa: S603 - vast script uit de repo, nep-binaries
            ["/bin/sh", str(ROOT / script)],
            capture_output=True,
            text=True,
            timeout=20,
            env={"PATH": f"{bin_dir}:{os.environ['PATH']}", "UIT": str(uit), **env},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        log = Path(f"{uit}.log")
        return uit, log.read_text() if log.exists() else ""

    def test_migrate_migreert_als_eigenaar_en_richt_rollen_in(self) -> None:
        _, log = self._draai("entrypoint.migrate.sh", {**GEHEIM, **ROL})
        self.assertIn("manage.py migrate --noinput | DATABASE_URL=postgres://eigenaar", log)
        self.assertIn(
            "manage.py db_rol_inrichten | DATABASE_URL=postgres://eigenaar"
            ":eigenaar-geheim@db/x APP=postgres://madeflow_app:app@db/x",
            log,
        )

    def test_migrate_zonder_app_rol_zoals_vroeger(self) -> None:
        _, log = self._draai("entrypoint.migrate.sh", GEHEIM)
        self.assertIn("manage.py migrate --noinput | DATABASE_URL=postgres://madeflow_app", log)
        self.assertNotIn("db_rol_inrichten", log)

    def test_web_met_migrate_service_migreert_niet_zelf(self) -> None:
        env = {"DATABASE_URL": GEHEIM["DATABASE_URL"], "MIGRATIE_IN_WEB": "0"}
        uit, log = self._draai("entrypoint.prod.sh", env)
        self.assertNotIn("migrate --noinput", log)
        self.assertIn("db_rol_controleer", log)
        self.assertTrue(Path(f"{uit}.gunicorn").exists())

    def test_web_zonder_migrate_service_migreert_en_wist_daarna(self) -> None:
        uit, log = self._draai("entrypoint.prod.sh", {**GEHEIM, **ROL})
        self.assertIn("migrate --noinput", log)
        omgeving = Path(f"{uit}.gunicorn").read_text()
        for naam in (*EIGENAAR_VARS, "DATABASE_URL_BACKUP"):
            self.assertNotIn(f"{naam}=", omgeving)
        self.assertIn("DATABASE_URL=postgres://madeflow_app", omgeving)

    def test_worker_met_app_rol_zonder_eigenaarswachtwoord(self) -> None:
        uit, _ = self._draai("entrypoint.worker.sh", {**GEHEIM, **ROL})
        omgeving = Path(f"{uit}.celery").read_text()
        for naam in (*EIGENAAR_VARS, "DATABASE_URL_BACKUP"):
            self.assertNotIn(f"{naam}=", omgeving)


@alleen_intern
class ComposeEigenaarTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        tekst = (ROOT / "docker-compose.prod.yml").read_text()
        self.diensten = yaml.safe_load(tekst)["services"]

    def test_alleen_migrate_en_db_kennen_de_eigenaar(self) -> None:
        for dienst in ("web", "worker", "mail-worker", "cron"):
            omgeving = self.diensten[dienst].get("environment", {})
            for naam in EIGENAAR_VARS:
                with self.subTest(dienst=dienst, naam=naam):
                    self.assertEqual(omgeving.get(naam), "")
        for dienst in ("web", "worker", "mail-worker"):
            with self.subTest(dienst=dienst):
                self.assertEqual(
                    self.diensten[dienst]["environment"].get("DATABASE_URL_BACKUP"), ""
                )
        self.assertNotIn("POSTGRES_PASSWORD", self.diensten["migrate"].get("environment", {}))

    def test_app_wacht_op_geslaagde_migrate(self) -> None:
        self.assertEqual(self.diensten["migrate"]["entrypoint"], "/app/entrypoint.migrate.sh")
        self.assertEqual(self.diensten["migrate"]["restart"], "no")
        self.assertEqual(self.diensten["web"]["environment"]["MIGRATIE_IN_WEB"], "0")
        for dienst in ("web", "worker", "mail-worker"):
            with self.subTest(dienst=dienst):
                self.assertEqual(
                    self.diensten[dienst]["depends_on"]["migrate"]["condition"],
                    "service_completed_successfully",
                )
        # Een mislukte migratie mag de backup niet stilleggen.
        self.assertNotIn("migrate", self.diensten["cron"]["depends_on"])
