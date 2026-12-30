"""De cron ziet alleen wat entrypoint.cron.sh doorgeeft, en dan heel.

De doorgeefmail-cron (send_gift_forward_mails) toetst GIFT_SHARE_BLOCK_ROUTES en
GIFT_REFERRAL_ROUTES; zonder die vars in de whitelist blijft de vrijgave in de
cron stil dicht. JSON-waarden bevatten spaties en quotes en moeten ongeschonden
door `. /app/.env.cron` (scripts/run_cron_command.sh) heen komen.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent
ROUTE_VARS = (
    "GIFT_REFERRAL_ROUTES_JSON",
    "GIFT_SHARE_BLOCK_ROUTES_JSON",
    "NEWSLETTER_BROADCAST_ROUTES_JSON",
)


class CronEnvWhitelistTests(SimpleTestCase):
    def _write_env(self, env: dict[str, str]) -> Path:
        """Draai het whitelist-deel van de entrypoint tegen een tijdelijk bestand."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = Path(tmp.name) / "env.cron"
        script = (ROOT / "entrypoint.cron.sh").read_text()
        script = script.split("# Install the crontab", 1)[0]
        script = script.replace("CRON_ENV=/app/.env.cron", f'CRON_ENV="{target}"')
        subprocess.run(  # noqa: S603 - vast script uit de repo, tijdelijk doel
            ["/bin/sh", "-c", script],
            check=True,
            capture_output=True,
            timeout=10,
            env={"PATH": os.environ["PATH"], **env},
        )
        return target

    def _source(self, envfile: Path, var: str) -> str:
        result = subprocess.run(  # noqa: S603 - leest alleen de tijdelijke fixture
            ["/bin/sh", "-c", f'set -a; . "{envfile}"; set +a; printf "%s" "${var}"'],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
            env={"PATH": os.environ["PATH"]},
        )
        return result.stdout

    def test_gift_and_broadcast_routes_survive_sourcing_intact(self) -> None:
        route = {
            "3:1": {
                "approval_reference": "akkoord van de productowner 2026-09-26",
                "provider": "postmark",
                "sender_domain": "mail.korenschoof.example",
                "stream": "outbound",
                "classification": "transactional",
            }
        }
        value = json.dumps(route)
        envfile = self._write_env({**dict.fromkeys(ROUTE_VARS, value), "SECRET_KEY": 'a b$c`d"e'})
        for var in ROUTE_VARS:
            self.assertEqual(json.loads(self._source(envfile, var)), route)
        self.assertEqual(self._source(envfile, "SECRET_KEY"), 'a b$c`d"e')

    def test_unlisted_and_empty_vars_stay_out(self) -> None:
        envfile = self._write_env({"NOT_WHITELISTED": "x", "GIFT_REFERRAL_ROUTES_JSON": ""})
        content = envfile.read_text()
        self.assertNotIn("NOT_WHITELISTED", content)
        self.assertNotIn("GIFT_REFERRAL_ROUTES_JSON", content)

    def test_mail_context_flag_reaches_cron_jobs(self) -> None:
        # Bounce-retry en generator draaien in de cron; zonder deze vlag in de whitelist
        # zou de cron bij een aangezette uitrolvlag stil NL blijven sturen (C69/C96).
        envfile = self._write_env({"MAIL_CONTEXT_EMISSION": "true"})
        self.assertEqual(self._source(envfile, "MAIL_CONTEXT_EMISSION"), "true")
        self.assertNotIn("MAIL_CONTEXT_EMISSION", self._write_env({}).read_text())

    def test_platform_digest_email_reaches_cron_unchanged(self) -> None:
        """Zonder whitelist valt de cron terug op de lege default en zwijgt het backup-alarm."""
        envfile = self._write_env({"PLATFORM_DIGEST_EMAIL": "beheer@example.com"})
        self.assertEqual(self._source(envfile, "PLATFORM_DIGEST_EMAIL"), "beheer@example.com")

    def test_digest_ratings_tenant_slug_reaches_cron_unchanged(self) -> None:
        """Zonder whitelist valt de cron terug op de lege default en verdwijnt het sterrenblok."""
        envfile = self._write_env({"DIGEST_RATINGS_TENANT_SLUG": "mijnbakkerij"})
        self.assertEqual(self._source(envfile, "DIGEST_RATINGS_TENANT_SLUG"), "mijnbakkerij")

    def test_eigen_installatie_instellingen_bereiken_cron(self) -> None:
        """Zonder whitelist mailt de cron van een eigen installatie naar de console."""
        waarden = {
            "EMAIL_SMTP_HOST": "mailpit",
            "EMAIL_SMTP_PORT": "1025",
            "MADEFLOW_DOMAIN": "localhost",
            "MADEFLOW_PRIVATE_APPS": "false",
            "PUBLIC_URL_SCHEME": "http",
            "PUBLIC_URL_PORT": "8080",
        }
        envfile = self._write_env(waarden)
        for var, waarde in waarden.items():
            self.assertEqual(self._source(envfile, var), waarde)

    def test_indexnow_key_reaches_cron(self) -> None:
        # ping_indexnow draait in de cron en stopt stil zonder sleutel; de wachtrij
        # liep daardoor vol en werd na 7 dagen weggegooid (docs/features/winkelpaginas.md).
        envfile = self._write_env({"INDEXNOW_KEY": "proef-sleutel"})
        self.assertEqual(self._source(envfile, "INDEXNOW_KEY"), "proef-sleutel")

    def test_eigenaarsrol_blijft_buiten_cron(self) -> None:
        """De eigenaars-URL mag niet in .env.cron en niet in de omgeving van cron (PID 1)."""
        envfile = self._write_env({"DATABASE_URL_EIGENAAR": "postgres://eigenaar:x@db/app"})
        self.assertNotIn("DATABASE_URL_EIGENAAR", envfile.read_text())
        script = (ROOT / "entrypoint.cron.sh").read_text().split("# Install the crontab", 1)[0]
        script = script.replace("CRON_ENV=/app/.env.cron", 'CRON_ENV="$(mktemp)"')
        result = subprocess.run(  # noqa: S603 - vast script uit de repo
            ["/bin/sh", "-c", script + '\nprintf "%s" "${DATABASE_URL_EIGENAAR:-leeg}"'],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
            env={"PATH": os.environ["PATH"], "DATABASE_URL_EIGENAAR": "postgres://e:x@db/app"},
        )
        self.assertTrue(result.stdout.endswith("leeg"), result.stdout)

    def test_met_backup_rol_geen_eigenaarswachtwoord_in_env_cron(self) -> None:
        envfile = self._write_env(
            {
                "POSTGRES_USER": "eigenaar",
                "POSTGRES_PASSWORD": "eigenaar-geheim",
                "DATABASE_URL_BACKUP": "postgres://madeflow_backup:b@db/x",
            }
        )
        inhoud = envfile.read_text()
        self.assertNotIn("POSTGRES_PASSWORD", inhoud)
        self.assertNotIn("POSTGRES_USER", inhoud)
        self.assertEqual(
            self._source(envfile, "DATABASE_URL_BACKUP"), "postgres://madeflow_backup:b@db/x"
        )

    def test_zonder_backup_rol_blijft_de_oude_backup_werken(self) -> None:
        envfile = self._write_env({"POSTGRES_USER": "eigenaar", "POSTGRES_PASSWORD": "geheim"})
        self.assertEqual(self._source(envfile, "POSTGRES_PASSWORD"), "geheim")

    def test_deadman_keys_reach_the_digest(self) -> None:
        # De digest (send_mail_digest, 00:05) draait in de cron. Zonder deze keys meldt
        # hij Sentry en PostHog als "uit (geen key)", terwijl web ze wel heeft.
        keys = (
            "SENTRY_API_TOKEN",
            "SENTRY_ORG",
            "SENTRY_PROJECT",
            "POSTHOG_PERSONAL_API_KEY",
            "POSTHOG_PROJECT_ID",
            "POSTHOG_API_HOST",
        )
        envfile = self._write_env({k: f"waarde-{k}" for k in keys})
        for key in keys:
            self.assertEqual(self._source(envfile, key), f"waarde-{key}")
