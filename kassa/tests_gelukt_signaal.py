"""Voelen en zien dat een toevoeging gelukt is (PLAN_KASSA_HANDHELD COMMIT_8).

``kassaTik.gelukt`` (static/js/kassa/tik.js): een trilling van 10 ms op touch en een korte puls
op het aantal-blokje en het totaal; het mandje en de tafel roepen hem alleen aan na een
geslaagde toevoeging.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

_KADER = """
var frames = [];
var requestAnimationFrame = function (f) { frames.push(f); };
function eenFrame() { var f = frames; frames = []; f.forEach(function (g) { g(); }); }
function frame() { eenFrame(); eenFrame(); }
var media = {'(pointer: coarse)': %(touch)s, '(prefers-reduced-motion: reduce)': %(rustig)s};
var trillen = [];
Object.defineProperty(globalThis, 'navigator', {configurable: true, value: {vibrate: function (ms) { trillen.push(ms); return true; }}});
var pulsen = 0, gestopt = 0, gezocht = [];
function el() {
  return {animate: function () { pulsen += 1; return {cancel: function () { gestopt += 1; }}; }};
}
// Een tegel (Verkoop en Bestelling) met zijn aantal-blokje.
var gepopt = undefined;
function tegel() { return {kassaGepopt: gepopt, querySelector: function () { return el(); }}; }
var document = {
  addEventListener: function () {},
  querySelectorAll: function (sel) { gezocht.push(sel); return sel.indexOf('data-pid') !== -1 ? [tegel(), tegel()] : [el()]; }
};
var window = {matchMedia: function (q) { return {matches: !!media[q]}; }};
%(tik)s
%(script)s
"""


def _draai(script: str, touch: bool = True, rustig: bool = False) -> object:
    code = _KADER % {
        "tik": (_BASIS / "static/js/kassa/tik.js").read_text(),
        "touch": "true" if touch else "false",
        "rustig": "true" if rustig else "false",
        "script": script,
    }
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


_STAND = "console.log(JSON.stringify({trillen: trillen, pulsen: pulsen, gestopt: gestopt}));"


@skipUnless(_NODE, "node ontbreekt")
class GeluktSignaalTests(SimpleTestCase):
    def test_een_toevoeging_een_trilling_en_een_puls(self) -> None:
        uit = _draai("window.kassaTik.gelukt(7); frame();" + _STAND)
        # Eén trilling; puls op het totaal en op de blokjes van product 7 (Verkoop en Bestelling).
        self.assertEqual(uit, {"trillen": [10], "pulsen": 3, "gestopt": 0})

    def test_zoekt_het_blokje_van_dat_product(self) -> None:
        uit = _draai("window.kassaTik.gelukt(7); frame(); console.log(JSON.stringify(gezocht));")
        self.assertIsInstance(uit, list)
        assert isinstance(uit, list)
        self.assertIn('.k-ptegel[data-pid="7"]', uit)

    def test_snel_achter_elkaar_stapelt_niet_op(self) -> None:
        uit = _draai(
            "window.kassaTik.gelukt(7); frame(); window.kassaTik.gelukt(7); frame();" + _STAND
        )
        self.assertEqual(uit, {"trillen": [10, 10], "pulsen": 6, "gestopt": 3})

    def test_geen_trilling_zonder_touch(self) -> None:
        uit = _draai("window.kassaTik.gelukt(7); frame();" + _STAND, touch=False)
        self.assertEqual(uit, {"trillen": [], "pulsen": 3, "gestopt": 0})

    def test_minder_beweging_wel_trillen_geen_puls(self) -> None:
        uit = _draai("window.kassaTik.gelukt(7); frame();" + _STAND, rustig=True)
        self.assertEqual(uit, {"trillen": [10], "pulsen": 0, "gestopt": 0})

    def test_blokje_dat_bij_de_tik_al_popte_niet_nog_eens(self) -> None:
        # C16c: het blokje popte bij de tik; de puls na de bonregel slaat het over, het totaal niet.
        uit = _draai("gepopt = Date.now(); window.kassaTik.gelukt(7); frame();" + _STAND)
        self.assertEqual(uit, {"trillen": [10], "pulsen": 1, "gestopt": 0})

    def test_losse_verkoop_alleen_het_totaal(self) -> None:
        uit = _draai("window.kassaTik.gelukt(null); frame();" + _STAND)
        self.assertEqual(uit, {"trillen": [10], "pulsen": 1, "gestopt": 0})


class GeluktAansluitingTests(SimpleTestCase):
    def test_tegel_draagt_het_product_id(self) -> None:
        bron = '{% include "orders/_product_picker.html" with kassa_tegel=True %}'
        self.assertIn("kassaTegelVul($el, p, $data)", Template(bron).render(Context({})))
        # Het effect zet data-pid (PLAN_KASSA_HANDHELD, openen: één effect per tegel).
        js = (_BASIS / "static/js/kassa/kassa_tegels.js").read_text()
        self.assertIn("el.setAttribute('data-pid', pid)", js)

    def test_mandje_en_tafel_melden_alleen_na_een_geslaagde_toevoeging(self) -> None:
        cart = (_BASIS / "static/js/kassa/cart.js").read_text()
        self.assertEqual(cart.count("window.kassaTik.gelukt("), 2)
        tafel = (_BASIS / "static/js/kassa/tafel_paneel.js").read_text()
        # Alleen in de res.ok-tak, direct na het vastleggen van het succes (dus niet bij een mislukte
        # toevoeging); de tikrij van feature 6f19abd28 heeft geen "if (!res.ok)" meer.
        self.assertLess(tafel.index("if (res.ok) {"), tafel.index("window.kassaTik.gelukt("))
        self.assertIn(
            "self._tafelTikGelukt = true;\n                    if (window.kassaTik) window.kassaTik.gelukt(",
            tafel,
        )
