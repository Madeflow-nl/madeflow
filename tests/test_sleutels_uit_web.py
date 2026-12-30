"""Beheersleutels niet in web (hardening na de koude audit, 11 dec 2026).

Met CF_API_TOKEN kan wie de app kraakt de tunnel-ingress herschrijven en klantdomeinen naar een
eigen server sturen. Daarom kent alleen de beheer-worker de Cloudflare-sleutels; web, worker,
mail-worker, cron en migrate niet. Bewaakt hier: de compose-diensten, de cron-whitelist, de
splitsing in scripts/deploy_compose_up.sh en de taakroute.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import yaml
from django.conf import settings
from django.test import SimpleTestCase

from core.test_base import alleen_intern

ROOT = Path(__file__).resolve().parent.parent
BASH = shutil.which("bash") or "/bin/bash"
BEHEER_SLEUTELS = ("CF_API_TOKEN", "CF_ACCOUNT_ID", "CF_TUNNEL_ID")
APP_DIENSTEN = ("web", "worker", "mail-worker", "cron", "migrate")
# Mappen die geen eigen broncode bevatten (of niet in de repo horen).
OVERSLAAN = {
    ".git",
    "node_modules",
    "staticfiles",
    "media",
    ".venv",
    "venv",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "htmlcov",
    "backups",
}


def _env_files(dienst: dict[str, Any]) -> list[str]:
    items: list[Any] = dienst.get("env_file") or []
    return [item["path"] if isinstance(item, dict) else item for item in items]


@alleen_intern
class ComposeTests(SimpleTestCase):
    def setUp(self) -> None:
        super().setUp()
        tekst = (ROOT / "docker-compose.prod.yml").read_text()
        self.diensten = yaml.safe_load(tekst)["services"]

    def test_app_diensten_lezen_het_beheerbestand_niet(self) -> None:
        for dienst in APP_DIENSTEN:
            with self.subTest(dienst=dienst):
                paden = _env_files(self.diensten[dienst])
                self.assertEqual(paden, ["${ENV_FILE:-.env}"])
                omgeving = self.diensten[dienst].get("environment", {}) or {}
                for naam in BEHEER_SLEUTELS:
                    self.assertNotIn(naam, omgeving)

    def test_alleen_de_beheer_worker_leest_het_beheerbestand(self) -> None:
        lezers = [
            naam
            for naam, dienst in self.diensten.items()
            if any("BEHEER_ENV_FILE" in p for p in _env_files(dienst))
        ]
        self.assertEqual(lezers, ["beheer-worker"])

    def test_beheer_worker_doet_alleen_de_beheerqueue(self) -> None:
        dienst = self.diensten["beheer-worker"]
        self.assertEqual(dienst["environment"]["CELERY_WORKER_QUEUES"], "beheer")
        self.assertEqual(dienst["entrypoint"], "/app/entrypoint.worker.sh")
        self.assertNotIn("ports", dienst)
        self.assertNotIn("volumes", dienst)
        # Zonder beheerbestand (lokaal, staging) start compose gewoon.
        beheer = [i for i in dienst["env_file"] if isinstance(i, dict)]
        self.assertEqual(beheer[0]["required"], False)
        # Ook de beheer-worker kent de eigenaarsrol niet.
        self.assertEqual(dienst["environment"]["DATABASE_URL_EIGENAAR"], "")
        self.assertEqual(dienst["environment"]["DATABASE_URL_BACKUP"], "")

    def test_andere_workers_doen_de_beheerqueue_niet(self) -> None:
        for dienst in ("worker", "mail-worker"):
            with self.subTest(dienst=dienst):
                queues = (self.diensten[dienst].get("environment") or {}).get(
                    "CELERY_WORKER_QUEUES", "celery"
                )
                self.assertNotIn("beheer", queues.split(","))


class CronWhitelistTests(SimpleTestCase):
    def test_cron_geeft_geen_cloudflare_sleutels_door(self) -> None:
        script = (ROOT / "entrypoint.cron.sh").read_text()
        for naam in BEHEER_SLEUTELS:
            with self.subTest(naam=naam):
                self.assertNotIn(naam, script)


class TaakrouteTests(SimpleTestCase):
    def test_cloudflare_taak_gaat_naar_de_beheerqueue(self) -> None:
        route = settings.CELERY_TASK_ROUTES["platform_admin.tasks.cloudflare_routes_taak"]
        self.assertEqual(route, {"queue": "beheer"})

    @alleen_intern
    def test_geen_andere_code_leest_het_cloudflare_token(self) -> None:
        """Alleen het beheerpad (cloudflare.py, tasks.py), settings en de audit noemen CF_API_TOKEN."""
        # Zonder git: de testcontainer heeft geen git, en een stil overgeslagen test bewaakt niets.
        uit = []
        for map_, submappen, bestanden in os.walk(ROOT):
            submappen[:] = [m for m in submappen if m not in OVERSLAAN]
            for naam in bestanden:
                if not naam.endswith(".py") or naam.startswith("test"):
                    continue
                pad = Path(map_) / naam
                if "CF_API_TOKEN" in pad.read_text(errors="ignore"):
                    uit.append(pad.relative_to(ROOT).as_posix())
        self.assertIn("platform_admin/cloudflare.py", uit, "zoektocht vond niets: verkeerde ROOT?")
        bron = sorted(p for p in uit if "/tests/" not in f"/{p}")
        self.assertEqual(
            bron,
            [
                "audit_checks/installaties.py",
                "bakery_backoffice/settings/deploy.py",
                "platform_admin/cloudflare.py",
                "platform_admin/tasks.py",
            ],
        )


SOPS_STUB = """#!/bin/sh
# Stub: geeft een vaste ontsleutelde env terug.
cat "$NEP_ENV"
"""

DOCKER_STUB = """#!/bin/sh
# Stub: legt vast wat compose zou krijgen, start niets.
cp "$ENV_FILE" "$VASTLEGGEN/app.env"
cp "$BEHEER_ENV_FILE" "$VASTLEGGEN/beheer.env"
printf '%s\\n' "$ENV_FILE" "$BEHEER_ENV_FILE" > "$VASTLEGGEN/paden"
"""


@alleen_intern
class DeploySplitsingTests(SimpleTestCase):
    def _draai(self, inhoud: str) -> tuple[subprocess.CompletedProcess[str], Path]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        map_ = Path(tmp.name)
        bin_ = map_ / "bin"
        bin_.mkdir()
        for naam, tekst in (("sops", SOPS_STUB), ("docker", DOCKER_STUB)):
            pad = bin_ / naam
            pad.write_text(tekst)
            pad.chmod(pad.stat().st_mode | stat.S_IXUSR)
        (map_ / "nep.env").write_text(inhoud)
        (map_ / "secrets.env.sops").write_text("versleuteld")
        vast = map_ / "vast"
        vast.mkdir()
        runtime = map_ / "run"
        runtime.mkdir()
        res = subprocess.run(  # noqa: S603 - vast script uit de repo, stubs in een tijdelijke map
            [BASH, str(ROOT / "scripts/deploy_compose_up.sh"), str(map_ / "secrets.env.sops")],
            cwd=ROOT,
            env={
                "PATH": f"{bin_}:{os.environ['PATH']}",
                "NEP_ENV": str(map_ / "nep.env"),
                "VASTLEGGEN": str(vast),
                "XDG_RUNTIME_DIR": str(runtime),
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
        return res, vast

    BASIS = (
        "SECRET_KEY=s\nDATABASE_URL=postgres://a\nFIELD_ENCRYPTION_KEY=f\nPOSTGRES_PASSWORD=p\n"
        "SENTRY_API_TOKEN=sentry\n"
    )

    def test_beheersleutels_gaan_alleen_naar_het_beheerbestand(self) -> None:
        res, vast = self._draai(
            self.BASIS + "CF_API_TOKEN=cf-geheim\nCF_ACCOUNT_ID=acc\nCF_TUNNEL_ID=tun\n"
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        app = (vast / "app.env").read_text()
        beheer = (vast / "beheer.env").read_text()
        for naam in BEHEER_SLEUTELS:
            with self.subTest(naam=naam):
                self.assertNotIn(f"{naam}=", app)
                self.assertIn(f"{naam}=", beheer)
        self.assertNotIn("cf-geheim", app)
        self.assertIn("SECRET_KEY=s", app)
        self.assertIn("SENTRY_API_TOKEN=sentry", app)
        # Het beheerbestand bevat niets anders dan de beheersleutels.
        namen = {r.split("=", 1)[0] for r in beheer.splitlines() if r}
        self.assertEqual(namen, set(BEHEER_SLEUTELS))

    def test_tijdelijke_bestanden_zijn_na_afloop_weg(self) -> None:
        res, vast = self._draai(self.BASIS + "CF_API_TOKEN=x\n")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        for pad in (vast / "paden").read_text().split():
            with self.subTest(pad=pad):
                self.assertFalse(Path(pad).exists())

    def test_zonder_beheersleutels_start_het_ook(self) -> None:
        res, vast = self._draai(self.BASIS + "CF_API_TOKEN=\n")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn("CF_API_TOKEN", (vast / "app.env").read_text())
        self.assertIn("SECRET_KEY=s", (vast / "app.env").read_text())
