"""Het bonvenster en de link "Laatste pinbon" in het verkoopscherm (CCV_9b, render-tests)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from django.conf import settings

from kassa.tests_pin_ccv import CcvKassaFixture


class PinbonSchermTests(CcvKassaFixture):
    def html(self) -> str:
        response = self.client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def terminals(self, html: str) -> list[dict[str, object]]:
        gevonden = re.search(r'<script id="kassa-terminals"[^>]*>(.*?)</script>', html, re.S)
        assert gevonden is not None
        data: list[dict[str, object]] = json.loads(gevonden.group(1))
        return data

    def test_venster_toont_de_drie_soorten_en_de_lege_staat(self) -> None:
        html = self.html()

        for tekst in (
            "Klantbon",
            "Winkelbon",
            "Journaalbon",
            "Er is nog geen pinbon op dit toestel.",
        ):
            with self.subTest(tekst=tekst):
                self.assertIn(tekst, html)
        self.assertIn('x-text="pinbonTekst"', html)  # tekst van de aanbieder, nooit als html
        self.assertNotIn('x-html="pinbonTekst"', html)

    def test_link_staat_in_het_betaalpaneel_en_vraagt_een_herdruk(self) -> None:
        html = self.html()

        self.assertIn("Laatste pinbon", html)
        self.assertIn('@click="openPinbon(true)"', html)
        self.assertIn('x-show="heeftPinbon()"', html)

    def test_het_scherm_weet_welke_terminal_van_ccv_is(self) -> None:
        """De link verschijnt alleen als de terminal van dit toestel van CCV is."""
        html = self.html()

        self.assertEqual([t["provider"] for t in self.terminals(html)], ["ccv"])
        self.assertIn("js/kassa/pinbon.js", html)
        self.assertIn("css/kassa/pinbon.css", html)

    def test_mollie_terminal_krijgt_geen_link(self) -> None:
        self.terminal.provider = "mollie"
        self.terminal.save(update_fields=["provider"])

        self.assertEqual([t["provider"] for t in self.terminals(self.html())], ["mollie"])

    def test_script_toont_na_pin_zonder_terminal_geen_bon(self) -> None:
        """Alleen de pin op de terminal opent het venster; anders kwam de bon van de vorige klant."""
        js = (Path(settings.BASE_DIR) / "static/js/kassa/verkoop.js").read_text()

        self.assertEqual(js.count("toonPinbonNaBetaling()"), 1)
        voor = js[: js.index("toonPinbonNaBetaling()")]
        self.assertIn("data.state === 'paid'", voor[-600:])
