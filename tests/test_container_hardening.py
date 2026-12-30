"""Container-hardening (plan hardening na de koude audit, punt 9; 12 dec 2026).

Bewaakt dat elke dienst zonder Linux-capabilities en met no-new-privileges start, op de vastgelegde
uitzonderingen na, en dat Redis een wachtwoord kan krijgen. De caps per
dienst zijn lokaal in Docker beproefd (zelf-installatie: web, worker, cron, caddy, redis, db).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from django.test import SimpleTestCase

from bakery_backoffice.settings.redis_url import redis_url_met_wachtwoord
from core.test_base import INTERNE_CHECKOUT, alleen_intern

ROOT = Path(__file__).resolve().parent.parent
NNP = "no-new-privileges:true"
# Uitzonderingen: precies deze caps, en waarom (zie de compose-bestanden).
CAPS = {
    "db": {"CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID"},
    "caddy": {"NET_BIND_SERVICE"},
}
ZONDER_CAP_DROP = {"cron"}  # draait als root; volgt met de back-upsessie


def _diensten(bestand: str) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((ROOT / bestand).read_text())
    diensten: dict[str, Any] = data["services"]
    return diensten


class ComposeHardeningTests(SimpleTestCase):
    def _controleer(self, bestand: str) -> None:
        for naam, dienst in _diensten(bestand).items():
            with self.subTest(bestand=bestand, dienst=naam):
                self.assertIn(NNP, dienst.get("security_opt", []))
                if naam in ZONDER_CAP_DROP:
                    continue
                self.assertEqual(dienst.get("cap_drop"), ["ALL"])
                self.assertEqual(set(dienst.get("cap_add", [])), CAPS.get(naam, set()))

    @alleen_intern
    def test_productie(self) -> None:
        self._controleer("docker-compose.prod.yml")

    def test_eigen_installatie(self) -> None:
        self._controleer("docker-compose.yml")

    def test_redis_draait_als_redis_met_wachtwoord(self) -> None:
        for bestand in ("docker-compose.prod.yml", "docker-compose.yml"):
            if not INTERNE_CHECKOUT and not (ROOT / bestand).exists():
                continue
            redis = _diensten(bestand)["redis"]
            with self.subTest(bestand=bestand):
                self.assertEqual(redis["user"], "redis")
                self.assertEqual(redis["environment"]["REDIS_PASSWORD"], "${REDIS_PASSWORD:-}")
                self.assertIn("--requirepass", redis["command"][-1])
                self.assertIn("grep -q PONG", redis["healthcheck"]["test"][-1])

    def test_cron_krijgt_het_redis_wachtwoord(self) -> None:
        self.assertIn("    REDIS_PASSWORD \\\n", (ROOT / "entrypoint.cron.sh").read_text())


class RedisUrlTests(SimpleTestCase):
    def test_zonder_wachtwoord_ongewijzigd(self) -> None:
        self.assertEqual(
            redis_url_met_wachtwoord("redis://redis:6379/0", ""), "redis://redis:6379/0"
        )

    def test_wachtwoord_erin_en_gecodeerd(self) -> None:
        self.assertEqual(
            redis_url_met_wachtwoord("redis://redis:6379/0", "a/b@c"),
            "redis://:a%2Fb%40c@redis:6379/0",
        )

    def test_bestaande_inlog_wint(self) -> None:
        url = "redis://:al@redis:6379/0"
        self.assertEqual(redis_url_met_wachtwoord(url, "nieuw"), url)
