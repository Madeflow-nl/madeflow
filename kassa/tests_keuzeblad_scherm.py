"""Keuzeblad op het kassascherm (PLAN_KEUZELIJSTEN COMMIT_27)."""

from __future__ import annotations

from pathlib import Path

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.tests_korting_verkooppaden import _kassier


@override_settings(ALLOWED_HOSTS=["*"])
class KeuzebladSchermTests(MadeFlowTestCase):
    kassa_host: str

    def test_shell_laadt_het_blad(self) -> None:
        kassa = _kassier(self, "kassablad")
        html = kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        for stuk in (
            "css/kassa/keuzeblad.css",
            "js/kassa/keuzeblad.js",
            'x-data="kassaKeuzebladScherm({ balie: false })"',
            "tikBonRegel(line, i)",
        ):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, html)

    def test_tik_op_een_bonregel_opent_het_blad(self) -> None:
        js = Path("static/js/kassa/bon.js").read_text()
        self.assertIn("window.keuzebladBewerk(line", js)

    def test_picker_vraagt_eerst_het_keuzeblad(self) -> None:
        js = Path("static/js/product-picker.js").read_text()
        self.assertIn("window.keuzebladStart(product, this)", js)
        self.assertIn("meerprijsIncl", js)

    def test_blad_bouwt_alleen_de_open_lijst(self) -> None:
        """C10c: verborgen lijsten bouwen kostte op de L2s ~500 ms bij IJsportie."""
        html = Path("templates/kassa/_keuzeblad.html").read_text()
        self.assertIn('x-for="l in actieveLijst()"', html)
        # Open/dicht via een klasse: x-show toont pas in een setTimeout (een frame later).
        self.assertIn(":class=\"{ 'is-dicht': !open }\"", html)
        self.assertNotIn('x-show="open"', html)
        self.assertNotIn('x-show="actief === i && isTab(l)"', html)

    def test_handheld_blad_zonder_schaduw_en_animatie(self) -> None:
        """C10c: schaduw en in-animatie op het volle-schermblad kostten 50-150 ms rasteren."""
        css = Path("static/css/kassa/keuzeblad.css").read_text()
        blok = css.split("@media (max-width: 768px) {", 1)[1].split("}\n}", 1)[0]
        self.assertIn("box-shadow: none", blok)
        self.assertEqual(blok.count("animation: none"), 2)
