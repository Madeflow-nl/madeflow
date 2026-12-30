"""HSTS een jaar (plan hardening na de koude audit, punt 10; 12 dec 2026)."""

from __future__ import annotations

import re
from pathlib import Path

from django.test import SimpleTestCase

from core.test_base import alleen_intern

ROOT = Path(__file__).resolve().parent.parent


class HstsTests(SimpleTestCase):
    def test_django_een_jaar(self) -> None:
        tekst = (ROOT / "bakery_backoffice/settings/deploy.py").read_text()
        self.assertIn('env.int("SECURE_HSTS_SECONDS", default=365 * 24 * 3600)', tekst)

    @alleen_intern
    def test_caddy_een_jaar(self) -> None:
        tekst = (ROOT / "Caddyfile").read_text()
        self.assertEqual(
            re.findall(r'Strict-Transport-Security "max-age=(\d+)"', tekst), ["31536000"]
        )
