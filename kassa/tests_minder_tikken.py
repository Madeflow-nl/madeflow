"""Minder tikken per bestelling op de handheld (PLAN_KASSA_HANDHELD COMMIT_16).

Vegen tussen categorieën (alleen op een smal scherm). De rij "Nu veel verkocht" is op wens van de productowner
weer weggehaald (15 dec 2026).
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from core.test_base import TwoTenantTestCase
from kassa.tests_korting_verkooppaden import _kassier

_BASIS = Path(settings.BASE_DIR)
_VEGEN = _BASIS / "static/js/kassa/vegen.js"


@override_settings(ALLOWED_HOSTS=["*"])
class VerkoopSchermTests(TwoTenantTestCase):
    kassa_host: str

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "kassa_nu")

    def test_verkoop_laadt_vegen_en_geen_rij_nu_veel_verkocht(self) -> None:
        resp = self.kassa.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("js/kassa/vegen.js", html)
        # Op wens van de productowner (15 dec 2026) weer weggehaald.
        self.assertNotIn("k-nu-kop", html)


class VegenTests(SimpleTestCase):
    """Vegen alleen op de handheld, passief en met een drempel tegen per ongeluk."""

    def test_alleen_op_een_smal_scherm(self) -> None:
        js = _VEGEN.read_text()
        self.assertIn("var HANDHELD = '(max-width: 640px)';", js)
        self.assertIn("!handheld()", js)

    def test_passief_en_zonder_tegelwerk(self) -> None:
        js = _VEGEN.read_text()
        self.assertEqual(js.count("addEventListener("), js.count("passive: true"))
        self.assertNotIn("preventDefault", js)
        self.assertNotIn("getClientRects", js)

    def test_drempel_tegen_per_ongeluk(self) -> None:
        js = _VEGEN.read_text()
        self.assertRegex(js, r"MIN_PX = [4-9]\d;")
        self.assertIn("Math.abs(dx) < 2 * Math.abs(dy)", js)

    def test_browser_scrolt_alleen_verticaal_op_de_handheld(self) -> None:
        css = re.sub(
            r"/\*.*?\*/", "", (_BASIS / "static/css/kassa/handheld_tik.css").read_text(), flags=re.S
        )
        binnen = css.split("@media (max-width: 640px)")[1]
        self.assertIn('[data-panel="verkoop"] .pos-product-grid { touch-action: pan-y; }', binnen)
