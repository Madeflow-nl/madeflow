"""Eén productbron voor de kiezers op de kassa (PLAN_KASSA_HANDHELD COMMIT_4).

Verkoop en Bestelling haalden elk de volle productlijst op. Nu deelt de kassa één bron
(static/js/kassa/productbron.js); de backoffice-kiezer haalt zelf, zoals voorheen.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

# Nep-fetch die elke URL telt en een kleine lijst teruggeeft; $watch en Alpine zijn niet nodig.
_KADER = """
var window = {}; var django = undefined; var gettext = function (s) { return s; };
var document = {body: {getAttribute: function () { return null; }}};
var geteld = [];
var fetch = function (url) {
  geteld.push(url);
  var data = url.indexOf('picker-categories') !== -1
    ? [{slug: 'ijs', name: 'IJs'}, {slug: 'koffie', name: 'Koffie'}]
    : url.indexOf('free-line-config') !== -1 ? {presets: [], vat_categories: []}
    : {products: [{id: 1, name: 'Coupe', categories: ['ijs'], prices: {}}], page: 1, total_pages: 1};
  return Promise.resolve({ok: true, json: function () { return Promise.resolve(data); },
                          text: function () { return Promise.resolve(JSON.stringify(data)); }});
};
%(bron)s
%(kiezer)s
function kiezer(opties) {
  var k = window.productPicker(opties);
  k.$watch = function () {};
  k.init();
  return k;
}
%(script)s
"""


def _draai(script: str) -> object:
    code = _KADER % {
        "bron": (_BASIS / "static/js/kassa/productbron.js").read_text(),
        "kiezer": (_BASIS / "static/js/product-picker.js").read_text(),
        "script": script,
    }
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class ProductbronTests(SimpleTestCase):
    def test_twee_kassakiezers_een_fetch_per_url(self) -> None:
        uit = _draai(
            """
            var o = {productbron: window.kassaProductbron, pageSize: 500, startOnFirstCategory: true};
            var a = kiezer(o), b = kiezer(o);
            setTimeout(function () {
              console.log(JSON.stringify({
                producten: geteld.filter(function (u) { return u.indexOf('picker-products') !== -1; }).length,
                categorieen: geteld.filter(function (u) { return u.indexOf('picker-categories') !== -1; }).length,
                a: a.products.length, b: b.products.length,
                start: [a.activeCategory, b.activeCategory]
              }));
            }, 20);
            """
        )
        self.assertEqual(
            uit, {"producten": 1, "categorieen": 1, "a": 1, "b": 1, "start": ["ijs", "ijs"]}
        )

    def test_andere_prijscategorie_of_zoekterm_haalt_zelf(self) -> None:
        # Misbruik: een andere prijscategorie krijgt nooit de lijst van een vorige.
        uit = _draai(
            """
            var bron = window.kassaProductbron;
            var a = kiezer({productbron: bron, pageSize: 500});
            var b = kiezer({productbron: bron, pageSize: 500, priceCategory: 'horeca'});
            a.loadProducts('cola', 1); a.loadProducts('cola', 1);
            setTimeout(function () {
              var p = geteld.filter(function (u) { return u.indexOf('picker-products') !== -1; });
              console.log(JSON.stringify({
                retail: p.filter(function (u) { return u.indexOf('price_category=retail') !== -1 && u.indexOf('search=&') !== -1; }).length,
                horeca: p.filter(function (u) { return u.indexOf('price_category=horeca') !== -1; }).length,
                zoek: p.filter(function (u) { return u.indexOf('search=cola') !== -1; }).length
              }));
            }, 20);
            """
        )
        self.assertEqual(uit, {"retail": 1, "horeca": 1, "zoek": 2})

    def test_wissel_van_prijscategorie_haalt_vers_maar_een_keer(self) -> None:
        uit = _draai(
            """
            var bron = window.kassaProductbron;
            var a = kiezer({productbron: bron, pageSize: 500}), b = kiezer({productbron: bron, pageSize: 500});
            var nu = Date.now; Date.now = function () { return nu() + 5000; };
            a.loadProducts('', 1, true); b.loadProducts('', 1, true);
            setTimeout(function () {
              console.log(JSON.stringify(geteld.filter(function (u) { return u.indexOf('picker-products') !== -1; }).length));
            }, 20);
            """
        )
        self.assertEqual(uit, 2)

    def test_kassa_bouwt_nooit_eerst_alles(self) -> None:
        # Producten pas in de kiezer als de startcategorie staat; anders eerst 175 tegels op "Alles".
        uit = _draai(
            """
            var echt = fetch, wacht = [];
            fetch = function (url) {
              var p = echt(url);
              if (url.indexOf('picker-categories') === -1) return p;
              return new Promise(function (r) { wacht.push(function () { r(p); }); });
            };
            var k = window.productPicker({productbron: window.kassaProductbron, pageSize: 500, startOnFirstCategory: true});
            var gezien = [];
            var lijst = [];
            Object.defineProperty(k, 'products', {
              get: function () { return lijst; },
              set: function (v) { lijst = v; gezien.push(k.activeCategory); }
            });
            k.$watch = function () {};
            k.init();
            setTimeout(function () {
              var voor = gezien.length;
              wacht.forEach(function (f) { f(); });
              setTimeout(function () { console.log(JSON.stringify({voor: voor, gezien: gezien})); }, 20);
            }, 20);
            """
        )
        self.assertEqual(uit, {"voor": 0, "gezien": ["ijs"]})

    def test_backoffice_kiezer_haalt_zelf(self) -> None:
        uit = _draai(
            """
            kiezer({pageSize: 50}); kiezer({pageSize: 50});
            setTimeout(function () {
              console.log(JSON.stringify(geteld.filter(function (u) { return u.indexOf('picker-products') !== -1; }).length));
            }, 20);
            """
        )
        self.assertEqual(uit, 2)


class ProductbronSchermTests(SimpleTestCase):
    def test_kassakiezers_gebruiken_de_bron_en_starten_op_een_categorie(self) -> None:
        for scherm in ("verkoop.html", "bestelling.html", "afhalen.html"):
            tekst = (_BASIS / "templates/kassa" / scherm).read_text()
            with self.subTest(scherm=scherm):
                self.assertIn("productbron: window.kassaProductbron", tekst)
                self.assertIn("startOnFirstCategory: true", tekst)

    def test_shell_laadt_de_bron_voor_de_kiezer(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertLess(shell.index("js/kassa/productbron.js"), shell.index("js/product-picker.js"))

    @skipUnless(_NODE, "node ontbreekt")
    def test_kiezer_neemt_verse_lijst_over_behalve_tijdens_zoeken(self) -> None:
        # COMMIT_9: na een wifi-hapering ververst de bron; de kiezer krijgt de nieuwe lijst zonder fetch.
        uit = _draai(
            """
            var bron = window.kassaProductbron;
            var a = kiezer({productbron: bron, pageSize: 500}), b = kiezer({productbron: bron, pageSize: 500});
            setTimeout(function () {
              var echt = fetch;
              fetch = function (url) {
                if (url.indexOf('picker-products') === -1) return echt(url);
                var d = {products: [{id: 2, name: 'Nieuw', categories: ['ijs'], prices: {}}], page: 1};
                return Promise.resolve({ok: true, text: function () { return Promise.resolve(JSON.stringify(d)); }});
              };
              b.productSearch = 'cola';
              bron.ververs(true).then(function () {
                console.log(JSON.stringify({a: a.products[0].name, b: b.products[0].name}));
              });
            }, 20);
            """
        )
        self.assertEqual(uit, {"a": "Nieuw", "b": "Coupe"})
