"""Tegels per categorie één keer bouwen (PLAN_KASSA_HANDHELD COMMIT_10b).

static/js/kassa/kiezer_groepen.js houdt per kiezer één platte lijst gebouwde tegels bij; een wissel
schrijft alleen een stijlregel. Deze tests draaien de module in node met nep-timers en een nep-Alpine
(effect draait direct, microtaken en timers komen in één rij die het script zelf leegt).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

_KADER = """
var rij = [];
var tikken = [];
globalThis.setTimeout = function (fn) { rij.push(['timer', fn]); return rij.length; };
globalThis.queueMicrotask = function (fn) { rij.push(['micro', fn]); };
var stijlen = [];
var scrollers = [];
var requestAnimationFrame = function (fn) { rij.push(['frame', fn]); };
var document = {
  documentElement: {scrollTop: 0, clientHeight: 700, scrollHeight: 5000},
  addEventListener: function (naam, fn) { if (naam === 'scroll') scrollers.push(fn); },
  head: {appendChild: function (s) { stijlen.push(s); }},
  createElement: function () { return {setAttribute: function () {}, textContent: ''}; }
};
var window = {
  requestIdleCallback: function (fn) { rij.push(['idle', fn]); },
  addEventListener: function (naam, fn) { if (naam === 'pointerdown') tikken.push(fn); }
};
var effecten = [];
window.Alpine = {raw: function (x) { return x; }, effect: function (fn) { effecten.push(fn); fn(); }};
%(groepen)s
function product(id, cat) { return {id: id, categories: [cat]}; }
// Een lange categorie (30 tegels, meer dan er in beeld passen).
function lang(k) {
  var veel = PRODUCTEN.slice();
  for (var i = 0; i < 30; i++) veel.push(product(100 + i, 'ijs'));
  k.categories.push({slug: 'ijs'});
  return veel;
}
function scrol(top) {
  document.documentElement.scrollTop = top;
  scrollers.forEach(function (fn) { fn({target: document}); });
}
var PRODUCTEN = [];
['brood', 'gebak', 'koffie'].forEach(function (cat, c) {
  for (var i = 0; i < 6; i++) PRODUCTEN.push(product(c * 10 + i, cat));
});
function kiezer(opVerkoop, start) {
  var k = window.kassaKiezerGroepen({init: function () {}});
  k.products = PRODUCTEN.slice();
  k.activeCategory = start || 'brood';
  k.categories = [{slug: 'brood'}, {slug: 'gebak'}, {slug: 'koffie'}];
  k.$el = {setAttribute: function () {}, getClientRects: function () { return [1]; },
           closest: function (sel) { return opVerkoop && sel === '[data-panel="verkoop"]' ? {} : null; }};
  k.init();
  return k;
}
// Wat Alpine doet bij een wijziging van products of activeCategory: het effect opnieuw.
function wijzig(k, veld, waarde) { k[veld] = waarde; effecten.forEach(function (fn) { fn(); }); }
function leeg(soort, max) {
  var n = 0;
  while (rij.length && n < (max || 1000)) {
    var i = soort ? rij.findIndex(function (x) { return x[0] === soort; }) : 0;
    if (i === -1) break;
    rij.splice(i, 1)[0][1](); n++;
  }
  return n;
}
function ids(k) { return k.kgTegels.map(function (p) { return p.id; }); }
function regel() { return stijlen[stijlen.length - 1].textContent; }
%(script)s
"""


def _draai(script: str) -> Any:
    code = _KADER % {
        "groepen": (_BASIS / "static/js/kassa/kiezer_groepen.js").read_text(),
        "script": script,
    }
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class KiezerGroepenTests(SimpleTestCase):
    def test_openen_bouwt_alleen_de_open_categorie(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            console.log(JSON.stringify({ids: ids(k), regel: regel()}));
            """
        )
        self.assertEqual(uit["ids"], [0, 1, 2, 3, 4, 5])
        self.assertIn(':not([data-k~="brood"])', uit["regel"])

    def test_wissel_heen_en_terug_bouwt_niets_opnieuw(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            var eerste = k.kgTegels[0];
            wijzig(k, 'activeCategory', 'gebak'); leeg('micro');
            var naGebak = ids(k);
            wijzig(k, 'activeCategory', 'brood'); leeg('micro');
            console.log(JSON.stringify({
              naGebak: naGebak, terug: ids(k), zelfde: k.kgTegels[0] === eerste, regel: regel()
            }));
            """
        )
        self.assertEqual(uit["naGebak"], [0, 1, 2, 3, 4, 5, 10, 11, 12, 13, 14, 15])
        self.assertEqual(uit["terug"], uit["naGebak"])
        self.assertTrue(uit["zelfde"])
        self.assertIn('[data-k~="brood"]', uit["regel"])

    def test_alles_en_losse_verkoop_bouwen_niets_en_verbergen_de_groepen(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false, 'all');
            leeg('micro');
            var alles = {ids: ids(k), regel: regel(), zonder: k.kgZonderGroep('all')};
            wijzig(k, 'activeCategory', '__diversen__'); leeg('micro');
            console.log(JSON.stringify({alles: alles, diversen: ids(k), zonder: k.kgZonderGroep('__diversen__')}));
            """
        )
        self.assertEqual(uit["alles"]["ids"], [])
        self.assertTrue(uit["alles"]["regel"].endswith("[data-k]{display:none}"))
        self.assertTrue(uit["alles"]["zonder"])
        self.assertEqual(uit["diversen"], [])
        self.assertTrue(uit["zonder"])

    def test_vooruit_bouwen_op_verkoop_in_stukjes_van_vier(self) -> None:
        uit = _draai(
            """
            var k = kiezer(true);
            leeg('micro');
            leeg('timer', 1);             // de wachttijd van 4 s
            leeg('idle', 1);
            var eerste = ids(k);
            leeg();
            console.log(JSON.stringify({eerste: eerste, eind: ids(k)}));
            """
        )
        self.assertEqual(uit["eerste"], [0, 1, 2, 3, 4, 5, 10, 11, 12, 13])
        self.assertEqual(
            uit["eind"], [0, 1, 2, 3, 4, 5, 10, 11, 12, 13, 14, 15, 20, 21, 22, 23, 24, 25]
        )

    def test_half_gebouwde_categorie_is_meteen_af_bij_een_wissel(self) -> None:
        uit = _draai(
            """
            var k = kiezer(true);
            leeg('micro'); leeg('timer', 1); leeg('idle', 1);   // gebak half (4 van 6)
            wijzig(k, 'activeCategory', 'gebak'); leeg('micro');
            console.log(JSON.stringify({ids: ids(k)}));
            """
        )
        self.assertEqual(uit["ids"], [0, 1, 2, 3, 4, 5, 10, 11, 12, 13, 14, 15])

    def test_lange_categorie_eerst_wat_in_beeld_komt(self) -> None:
        # Alleen wat in beeld komt (handheld 1a): eerst 24, de rest in rustige tijd per vier.
        uit = _draai(
            """
            var k = kiezer(false);
            wijzig(k, 'products', lang(k)); leeg('micro');
            wijzig(k, 'activeCategory', 'ijs'); leeg('micro');
            var eerst = ids(k).filter(function (id) { return id >= 100; }).length;
            leeg('idle', 1);
            var naStap = ids(k).filter(function (id) { return id >= 100; }).length;
            leeg();
            console.log(JSON.stringify({eerst: eerst, naStap: naStap, eind: ids(k).filter(function (id) { return id >= 100; }).length}));
            """
        )
        self.assertEqual(uit, {"eerst": 24, "naStap": 28, "eind": 30})

    def test_scrollen_naar_het_eind_bouwt_meteen_bij(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            wijzig(k, 'products', lang(k)); leeg('micro');
            wijzig(k, 'activeCategory', 'ijs'); leeg('micro');
            scrol(100); leeg('frame');
            var boven = ids(k).filter(function (id) { return id >= 100; }).length;
            scrol(4400); leeg('frame');
            console.log(JSON.stringify({boven: boven, eind: ids(k).filter(function (id) { return id >= 100; }).length}));
            """
        )
        self.assertEqual(uit, {"boven": 24, "eind": 30})

    def test_vooruit_bouwt_van_andere_categorieen_alleen_wat_in_beeld_komt(self) -> None:
        uit = _draai(
            """
            var k = kiezer(true);
            wijzig(k, 'products', lang(k)); leeg('micro');
            leeg('timer', 1);
            leeg();
            console.log(JSON.stringify({ijs: ids(k).filter(function (id) { return id >= 100; }).length, alles: ids(k).length}));
            """
        )
        # brood, gebak en koffie (6 elk) helemaal, van ijs alleen de eerste 24.
        self.assertEqual(uit, {"ijs": 24, "alles": 42})

    def test_nieuwe_lijst_houdt_de_gebouwde_tegels(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            // Verse lijst: nieuwe objecten, één brood weg, één brood erbij, gebak nog niet gebouwd.
            var vers = PRODUCTEN.filter(function (p) { return p.id !== 2; })
              .map(function (p) { return {id: p.id, categories: p.categories, vers: true}; });
            vers.push({id: 6, categories: ['brood'], vers: true});
            wijzig(k, 'products', vers); leeg('micro');
            console.log(JSON.stringify({ids: ids(k), vers: k.kgTegels.every(function (p) { return p.vers; })}));
            """
        )
        self.assertEqual(uit["ids"], [0, 1, 3, 4, 5, 6])
        self.assertTrue(uit["vers"])

    def test_buiten_verkoop_geen_vooruit_bouwen(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            var taken = leeg();
            console.log(JSON.stringify({taken: taken, ids: ids(k)}));
            """
        )
        self.assertEqual(uit, {"taken": 0, "ids": [0, 1, 2, 3, 4, 5]})

    def test_na_een_aanraking_wacht_het_vooruit_bouwen(self) -> None:
        uit = _draai(
            """
            var k = kiezer(true);
            leeg('micro'); leeg('timer', 1);
            tikken.forEach(function (fn) { fn(); });
            leeg('idle', 1);                 // eerste stukje is al ingepland: dat loopt nog
            leeg('idle', 1);                 // het volgende wacht nu op een timer, niet op rust
            console.log(JSON.stringify({soorten: rij.map(function (x) { return x[0]; })}));
            """
        )
        self.assertEqual(uit["soorten"], ["timer"])

    def test_zoeken_blijft_in_de_tegels(self) -> None:
        """De productowner 15 dec: zoeken traag (lijstweergave, 5,6 s bij één letter op de Sunmi)."""
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            k.filteredProducts = [product(21, 'koffie'), product(2, 'brood')];
            wijzig(k, 'productSearch', 'ko'); leeg('micro');
            var zoek = {ids: ids(k), regel: regel(), tegels: k.useTileView, zonder: k.kgZonderGroep('all')};
            wijzig(k, 'productSearch', ''); leeg('micro');
            console.log(JSON.stringify({zoek: zoek, terug: regel(), sleutel: k.kgSleutel(product(7, 'gebak'))}));
            """
        )
        self.assertEqual(uit["zoek"]["ids"], [0, 1, 2, 3, 4, 5, 21])
        self.assertTrue(uit["zoek"]["tegels"])
        self.assertFalse(uit["zoek"]["zonder"])
        regel = uit["zoek"]["regel"]
        self.assertIn("[data-k]{display:none}", regel)
        self.assertIn('.k-tegelvak[data-k~="p21"]{display:contents}', regel)
        self.assertLess(regel.index('"p21"'), regel.index('"p2"'))
        self.assertIn(':not([data-k~="brood"])', uit["terug"])
        self.assertEqual(uit["sleutel"], "gebak p7")

    def test_zoeken_toont_hooguit_zoek_max_treffers(self) -> None:
        uit = _draai(
            """
            var k = kiezer(false);
            leeg('micro');
            k.filteredProducts = lang(k).filter(function (p) { return p.id >= 100; });
            wijzig(k, 'productSearch', 'i'); leeg('micro');
            console.log(JSON.stringify({n: (regel().match(/display:contents/g) || []).length}));
            """
        )
        self.assertEqual(uit["n"], 24)
