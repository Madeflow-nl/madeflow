"""Stijlfundament van de kassa zoals de demo (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_02)."""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import override_settings

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from kassa.tests_korting_verkooppaden import _kassier

_CSS = Path(settings.BASE_DIR) / "static/css/kassa/kassa_stijl.css"


@override_settings(ALLOWED_HOSTS=["*"])
class KassaStijlTests(MadeFlowTestCase):
    kassa_host: str

    def _html(self) -> str:
        kassa = _kassier(self, "kassa_stijl")
        resp = kassa.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_shell_laadt_stijlfundament_na_uitstraling(self) -> None:
        html = self._html()
        self.assertIn("css/kassa/kassa_stijl.css", html)
        self.assertLess(
            html.index("css/kassa/uitstraling.css"), html.index("css/kassa/kassa_stijl.css")
        )

    def test_shell_laadt_de_letters_van_de_demo(self) -> None:
        html = self._html()
        self.assertIn("family=Fraunces", html)
        self.assertIn("family=Outfit", html)

    def test_zaak_zonder_brandkit_rendert(self) -> None:
        BrandKit.objects.filter(tenant=self.tenant).delete()
        self.assertIn("css/kassa/kassa_stijl.css", self._html())

    def test_scroll_sprong_dicht_met_clip(self) -> None:
        stijl = (Path(settings.BASE_DIR) / "kassa/templates/kassa/_shell_styles.html").read_text()
        self.assertRegex(stijl, r"\.k-content \{ overflow: hidden; overflow: clip; \}")


class KassaStijlTokensTests(MadeFlowTestCase):
    def test_kleuren_komen_uit_de_huisstijl(self) -> None:
        css = _CSS.read_text()
        for token, bron in (
            ("--k-bg", "--color-background"),
            ("--k-ink", "--color-text"),
            ("--k-accent", "--color-accent"),
            ("--k-accent-wash", "--color-accent-light"),
            ("--k-warn", "--color-warning"),
        ):
            self.assertRegex(css, rf"{re.escape(token)}: var\({re.escape(bron)}[,)]")

    def test_letters_van_de_demo_ook_voor_huisstijl_letters(self) -> None:
        css = _CSS.read_text()
        self.assertIn("--font-heading: var(--k-font-kop);", css)
        self.assertIn("--font-ui: var(--k-font-ui);", css)

    def test_alleen_de_bon_heeft_eigen_hex(self) -> None:
        for regel in _CSS.read_text().splitlines():
            if re.search(r"#[0-9a-fA-F]{3,8}\b", regel) and "--k-bon-" not in regel:
                self.assertRegex(regel, r"#fff\)|#526D48\)", regel)
