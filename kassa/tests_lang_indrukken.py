"""Lang indrukken op een producttegel (PLAN_KASSA_HANDHELD COMMIT_13b).

``static/js/kassa/lang_indrukken.js`` in een nep-DOM: lang indrukken opent het menu en zet niets op de
bon, 2x-5x en "Extra's of zonder" doen wat ze zeggen, scrollen breekt af, en alleen de klik die bij
het lang indrukken zelf hoort wordt ingeslikt.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

_KADER = """
var klok = 1000;
Date.now = function () { return klok; };
var timers = {}; var timerId = 0;
var setTimeout = function (f, ms) { timerId += 1; timers[timerId] = {f: f, op: klok + ms}; return timerId; };
var clearTimeout = function (id) { delete timers[id]; };
function wacht(ms) {
  klok += ms;
  for (var id in timers) if (timers[id].op <= klok) { var f = timers[id].f; delete timers[id]; f(); }
}
var luisteraars = {};
function el(extra) {
  var o = { hidden: false, attrs: {}, classList: { contains: function () { return false; } },
            getAttribute: function (k) { return this.attrs[k]; } };
  for (var k in extra || {}) o[k] = extra[k];
  return o;
}
var toegevoegd = 0, bladOpen = 0;
var product = { name: 'Coupe', keuzelijsten: [{ min: 0, keuzes: [{id: 1}, {id: 2}] }] };
var data = { p: product, tileClick: function () { toegevoegd += 1; } };
var tegel = el({ closest: function (sel) { return sel === '.k-ptegel' ? tegel : null; } });
var naam = el(), keuzesKnop = el(), aantalRij = el();
var menu = el({ hidden: true, querySelector: function (sel) {
  if (sel === '[data-k-langmenu-naam]') return naam;
  if (sel === '[data-a="keuzes"]') return keuzesKnop;
  return aantalRij;
} });
function knop(a) { return el({ attrs: {'data-a': a}, closest: function (s) { return s === 'button[data-a]' ? this : null; } }); }
var document = {
  addEventListener: function (type, f) { (luisteraars[type] = luisteraars[type] || []).push(f); },
  querySelector: function () { return menu; }
};
var navigator = {};
var window = {
  matchMedia: function () { return { matches: true }; },
  Alpine: { $data: function () { return data; } },
  keuzebladStartOpen: function () { bladOpen += 1; },
  kassaTik: { los: function () {}, direct: function () { return true; } }
};
%(bron)s
function stuur(type, extra) {
  var e = { type: type, button: 0, target: tegel, clientX: 50, clientY: 50, tegen: false,
            preventDefault: function () {}, stopImmediatePropagation: function () { this.tegen = true; } };
  for (var k in extra || {}) e[k] = extra[k];
  (luisteraars[type] || []).forEach(function (f) { if (!e.tegen) f(e); });
  return e;
}
%(script)s
"""


def _node(script: str) -> object:
    bron = (_BASIS / "static/js/kassa/lang_indrukken.js").read_text()
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", _KADER % {"bron": bron, "script": script}],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class LangIndrukkenTests(SimpleTestCase):
    def test_lang_indrukken_opent_het_menu_en_voegt_niets_toe(self) -> None:
        uit = _node(
            "stuur('pointerdown'); wacht(500); stuur('pointerup'); var e = stuur('click');"
            "console.log(JSON.stringify([menu.hidden, naam.textContent, toegevoegd, e.tegen]));"
        )
        self.assertEqual(uit, [False, "Coupe", 0, True])

    def test_kort_tikken_opent_niets(self) -> None:
        uit = _node(
            "stuur('pointerdown'); wacht(100); stuur('pointerup'); wacht(600);"
            "var e = stuur('click'); console.log(JSON.stringify([menu.hidden, e.tegen]));"
        )
        self.assertEqual(uit, [True, False])

    def test_scrollen_breekt_af(self) -> None:
        uit = _node(
            "stuur('pointerdown'); stuur('pointermove', {clientY: 80}); wacht(600);"
            "console.log(menu.hidden);"
        )
        self.assertIs(uit, True)

    def test_drie_keer_op_de_bon(self) -> None:
        uit = _node(
            "stuur('pointerdown'); wacht(500); stuur('pointerup'); stuur('click');"
            "stuur('pointerdown', {target: knop('3')}); stuur('click', {target: knop('3')});"
            "console.log(JSON.stringify([toegevoegd, menu.hidden]));"
        )
        self.assertEqual(uit, [3, True])

    def test_extras_of_zonder_opent_het_keuzeblad(self) -> None:
        uit = _node(
            "stuur('pointerdown'); wacht(500); stuur('pointerup');"
            "stuur('pointerdown', {target: knop('keuzes')}); stuur('click', {target: knop('keuzes')});"
            "console.log(JSON.stringify([bladOpen, toegevoegd]));"
        )
        self.assertEqual(uit, [1, 0])

    def test_menu_teksten_vertaald_in_de_template(self) -> None:
        html = render_to_string("kassa/_lang_indrukken.html")
        self.assertIn("Extra's of zonder", html)
        self.assertIn("data-k-langmenu hidden", html)
