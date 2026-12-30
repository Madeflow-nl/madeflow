"""Niets zwaars tussen loslaten en bonregel (PLAN_KASSA_HANDHELD COMMIT_10a).

De reserveringsmelding maakte bij de eerste tik synchroon een AudioContext aan (~100 ms op de handheld,
precies in de taak van die tik). Nu pas na het eerstvolgende frame, één keer per opening.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

from kassa.tests_direct_reageren import _cart

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

# Nep-browser: listeners per type, frames en timers die de test zelf afspeelt, een tellende AudioContext.
_KADER = """
var luisteraars = {}, frames = [], timers = [], gemaakt = 0;
var document = {
  getElementById: function () { return {getAttribute: function () { return '/x/'; }}; },
  addEventListener: function (t, f) { (luisteraars[t] = luisteraars[t] || []).push(f); },
  cookie: ''
};
var window = {
  fetch: function () { return new Promise(function () {}); },
  AudioContext: function () { gemaakt += 1; this.state = 'running'; }
};
var requestAnimationFrame = function (f) { frames.push(f); };
var setTimeout = function (f) { timers.push(f); };
var setInterval = function () {};
function stuur(t) { (luisteraars[t] || []).forEach(function (f) { f({type: t}); }); }
function frame() { var f = frames; frames = []; f.forEach(function (g) { g(); }); }
function taken() { var t = timers; timers = []; t.forEach(function (g) { g(); }); }
%(script)s
"""


def _draai(test: str) -> object:
    code = _KADER % {
        "script": (_BASIS / "static/js/kassa/reserveringsmelding.js").read_text() + test
    }
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class TikPadTests(SimpleTestCase):
    def test_eerste_tik_maakt_geen_audio_in_zijn_eigen_taak(self) -> None:
        uit = _draai(
            "stuur('pointerdown'); stuur('pointerup'); var tijdensTik = gemaakt;"
            " frame(); var naFrame = gemaakt; taken();"
            " console.log(JSON.stringify({tik: tijdensTik, frame: naFrame, daarna: gemaakt}));"
        )
        self.assertEqual(uit, {"tik": 0, "frame": 0, "daarna": 1})

    def test_audio_een_keer_per_opening(self) -> None:
        uit = _draai(
            "stuur('pointerup'); stuur('pointerup'); frame(); taken();"
            " stuur('pointerup'); frame(); taken(); console.log(JSON.stringify(gemaakt));"
        )
        self.assertEqual(uit, 1)

    def test_pointerdown_alleen_doet_niets(self) -> None:
        # Een veeg (pointerdown zonder loslaten op de tegel) hoort ook niets te starten.
        uit = _draai(
            "stuur('pointerdown'); frame(); taken(); console.log(JSON.stringify(gemaakt));"
        )
        self.assertEqual(uit, 0)


@skipUnless(_NODE, "node ontbreekt")
class AantallenKaartTests(SimpleTestCase):
    def test_alleen_het_gewijzigde_product_wordt_geschreven(self) -> None:
        # Nep-Alpine met een kaart die schrijfacties telt: één tik op product 2 raakt alleen product 2.
        uit = _cart(
            "var effecten = [], geschreven = [];"
            "window.Alpine = {effect: function (f) { effecten.push(f); f(); }, raw: function (x) { return x.__raw || x; }};"
            "var Alpine = window.Alpine;"
            "var c = window.kassaCartMixin(); var ruw = {};"
            "c._qtyKaart = new Proxy(ruw, {get: function (o, k) { return k === '__raw' ? ruw : o[k]; },"
            " set: function (o, k, v) { geschreven.push(k + '=' + v); o[k] = v; return true; }});"
            "var kaart = c._qtyKaart;"
            "c.orderLines = [{productId: 1, qty: 2}]; c.qtyInCart(1); geschreven = [];"
            "c.orderLines.push({productId: 2, qty: 1}); effecten[0]();"
            "var na = geschreven.slice(); geschreven = [];"
            "c.orderLines = [{productId: 2, qty: 1}]; effecten[0]();"
            "console.log(JSON.stringify({tik: na, weg: geschreven, zelfde: c._qtyKaart === kaart,"
            " aantallen: [c.qtyInCart(1), c.qtyInCart(2)]}));"
        )
        self.assertEqual(uit, {"tik": ["2=1"], "weg": ["1=0"], "zelfde": True, "aantallen": [0, 1]})
