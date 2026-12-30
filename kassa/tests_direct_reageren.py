"""Tegels reageren direct op een tik (PLAN_KASSA_HANDHELD COMMIT_7).

- ``static/js/kassa/tik.js``: ingedrukt na 50 ms stilte (of bij loslaten), de klik zelf geven bij een korte tik en
  de klik van de browser daarna inslikken; scrollen of lang drukken voegt niets toe.
- ``static/js/kassa/cart.js``: één telling per mandjewijziging voor alle tegels, één formatter.
- ``templates/orders/_product_picker.html``: het uitklapvak alleen in de DOM als het open is.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")

# Nep-DOM: één tegel, listeners per type, een klok die de test zelf zet.
_TIK_KADER = """
var klok = 1000;
Date.now = function () { return klok; };
var frames = [];
var requestAnimationFrame = function (f) { frames.push(f); };
var timers = {}; var timerId = 0;
var setTimeout = function (f, ms) { timerId += 1; timers[timerId] = {f: f, op: klok + ms}; return timerId; };
var clearTimeout = function (id) { delete timers[id]; };
function wacht(ms) {
  klok += ms;
  for (var id in timers) if (timers[id].op <= klok) { var f = timers[id].f; delete timers[id]; f(); }
}
var luisteraars = {};
function maakKlassen() {
  var set = {};
  return {
    add: function (k) { set[k] = true; },
    remove: function (k) { delete set[k]; },
    contains: function (k) { return !!set[k]; }
  };
}
var kliks = 0;
var tegel = { classList: maakKlassen(), click: function () { kliks += 1; } };
tegel.closest = function (sel) { return sel.indexOf('.k-ptegel') >= 0 ? tegel : null; };
var document = {
  addEventListener: function (type, f) { (luisteraars[type] = luisteraars[type] || []).push(f); }
};
var window = {};
%(tik)s
function stuur(type, extra) {
  var e = { type: type, button: 0, target: tegel, clientX: 50, clientY: 50, isTrusted: true,
            tegengehouden: false,
            preventDefault: function () {},
            stopImmediatePropagation: function () { this.tegengehouden = true; } };
  for (var k in extra || {}) e[k] = extra[k];
  (luisteraars[type] || []).forEach(function (f) { f(e); });
  // De klik van de browser bereikt Alpine alleen als hij niet is ingeslikt.
  if (type === 'click' && !e.tegengehouden) kliks += 1;
  return e;
}
function frame() { var f = frames; frames = []; f.forEach(function (x) { x(); }); }
function tik(ms) {
  // Eerst het frame (oplichten, cijfer), dan pas de eigen klik (handheld 12 dec).
  stuur('pointerdown'); wacht(ms || 60); stuur('pointerup'); frame(); wacht(0); wacht(30); stuur('click');
}
%(script)s
"""

_CART_KADER = """
var window = {}; var django = undefined;
%(cart)s
%(script)s
"""


def _node(code: str) -> object:
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


def _tik(script: str) -> object:
    bron = (_BASIS / "static/js/kassa/tik.js").read_text()
    return _node(_TIK_KADER % {"tik": bron, "script": script})


def _cart(script: str) -> object:
    bron = (_BASIS / "static/js/kassa/cart.js").read_text()
    return _node(_CART_KADER % {"cart": bron, "script": script})


@skipUnless(_NODE, "node ontbreekt")
class TikTests(SimpleTestCase):
    def test_ingedrukt_meteen_bij_aanraken(self) -> None:
        # C16a (productowner 14 dec, "een kleine vertraging"): oplichten in dezelfde taak als pointerdown.
        uit = _tik(
            "var k = function () { return tegel.classList.contains('is-ingedrukt'); };"
            "stuur('pointerdown'); var a = k(); wacht(50); var b = k();"
            "stuur('pointerup'); frame(); var c = k(); wacht(120);"
            "console.log(JSON.stringify([a, b, c, k()]));"
        )
        # Na het loslaten blijft de tegel 120 ms opgelicht: ook een snelle tik zie je.
        self.assertEqual(uit, [True, True, True, False])

    def test_snelle_tik_licht_toch_op(self) -> None:
        uit = _tik(
            "stuur('pointerdown'); wacht(20); stuur('pointerup');"
            "console.log(tegel.classList.contains('is-ingedrukt'));"
        )
        self.assertIs(uit, True)

    def test_een_tik_is_een_regel(self) -> None:
        self.assertEqual(_tik("tik(); console.log(kliks);"), 1)

    def test_snel_dubbel_tikken_is_twee_niet_drie(self) -> None:
        self.assertEqual(_tik("tik(40); wacht(20); tik(40); console.log(kliks);"), 2)

    def test_snel_tikken_blijft_oplichten(self) -> None:
        # De timer van de vorige tik haalt het oplichten van de volgende niet weg (productowner 12 dec).
        uit = _tik(
            "var k = function () { return tegel.classList.contains('is-ingedrukt'); };"
            "stuur('pointerdown'); wacht(20); stuur('pointerup'); frame(); wacht(60);"
            "stuur('pointerdown'); wacht(20); stuur('pointerup'); frame(); wacht(70); var a = k();"
            "wacht(60); console.log(JSON.stringify([a, k()]));"
        )
        self.assertEqual(uit, [True, False])

    def test_klik_pas_na_het_frame_bij_cijfer_vooruit(self) -> None:
        # Eerst tekenen (oplichten en cijfer), dan de bon: de klik valt na het eerste frame.
        uit = _tik(
            "window.kassaTegelAantal = function () {}; window.kassaTegelVul = function () {};"
            "var data = {p: {id: 1}, getQtyInLines: function () { return 0; }};"
            "window.Alpine = {$data: function () { return data; }};"
            "stuur('pointerdown'); wacht(50); stuur('pointerup'); var a = kliks;"
            "frame(); wacht(0); console.log(JSON.stringify([a, kliks]));"
        )
        self.assertEqual(uit, [0, 1])

    def test_klik_meteen_zonder_cijfer_vooruit(self) -> None:
        # Keuzeblad of uitklapvak: niets vooruit te tekenen, dus niet een frame wachten (C10e).
        uit = _tik(
            "var data = {p: {id: 1, keuzelijsten: [{min: 1, keuzes: [{id: 1}, {id: 2}]}]},"
            "            getQtyInLines: function () { return 0; }};"
            "window.kassaTegelAantal = function () {}; window.Alpine = {$data: function () { return data; }};"
            "stuur('pointerdown'); frame(); wacht(50); stuur('pointerup'); console.log(kliks);"
        )
        self.assertEqual(uit, 1)

    def test_cijfer_vooruit_bij_direct_product(self) -> None:
        # Nep-Alpine: een tegel zonder keuze krijgt het nieuwe aantal al vóór de klik; na de klik
        # zet kassaTegelVul het echte aantal (hier: toegevoegd, dus gelijk).
        uit = _tik(
            "var gezet = []; var aantal = 2;"
            "window.kassaTegelAantal = function (el, n) { gezet.push(n); };"
            "window.kassaTegelVul = function (el, p, d) { gezet.push('echt ' + d.getQtyInLines(p.id)); };"
            "var data = {p: {id: 7, keuzelijsten: [{min: 0, keuzes: [{id: 1}, {id: 2}]}]},"
            "            getQtyInLines: function () { return aantal; }};"
            "window.Alpine = {$data: function () { return data; }};"
            "tegel.click = function () { kliks += 1; aantal += 1; };"
            "stuur('pointerdown'); wacht(50); stuur('pointerup'); var a = gezet.slice();"
            "frame(); wacht(0); wacht(0); console.log(JSON.stringify([a, gezet]));"
        )
        self.assertEqual(uit, [[3], [3, "echt 3"]])

    def test_geen_cijfer_vooruit_bij_keuze(self) -> None:
        # Verplichte lijst met echte keus of een Personen-lijst: het blad opent, dus geen cijfer.
        uit = _tik(
            "var gezet = [];"
            "window.kassaTegelAantal = function (el, n) { gezet.push(n); };"
            "window.kassaTegelVul = function () {};"
            "var lijsten = [[{min: 1, keuzes: [{id: 1}, {id: 2}]}],"
            "               [{min: 0, keuzes: [{id: 1, getal: 1}, {id: 2, getal: 2}]}]];"
            "var data = {p: null, getQtyInLines: function () { return 0; }};"
            "window.Alpine = {$data: function () { return data; }};"
            "lijsten.forEach(function (l) { data.p = {id: 1, keuzelijsten: l};"
            "  stuur('pointerdown'); wacht(50); stuur('pointerup'); frame(); wacht(0); wacht(700); });"
            "console.log(JSON.stringify(gezet));"
        )
        self.assertEqual(uit, [])

    def test_heel_snelle_tik_eerst_oplichten_dan_klikken(self) -> None:
        # Korter dan 50 ms: het oplichten staat nog niet in beeld, dus eerst een frame (productowner 12 dec).
        uit = _tik(
            "stuur('pointerdown'); wacht(20); stuur('pointerup'); var a = kliks;"
            "frame(); wacht(0); console.log(JSON.stringify([a, kliks]));"
        )
        self.assertEqual(uit, [0, 1])

    def test_keuzes_in_het_keuzeblad_reageren_ook_direct(self) -> None:
        # De productowner 12 dec: smaken kiezen voelde traag zonder eigen oplichten.
        bron = (_BASIS / "static/js/kassa/tik.js").read_text()
        self.assertIn("'.k-ptegel, .k-blad-chip'", bron)
        css = (_BASIS / "static/css/kassa/tegels.css").read_text()
        self.assertIn(".k-blad-chip.is-ingedrukt", css)

    def test_scrollen_voegt_niets_toe(self) -> None:
        uit = _tik(
            "stuur('pointerdown'); stuur('pointermove', {clientY: 80}); stuur('pointercancel');"
            "wacht(100); console.log(JSON.stringify([kliks, tegel.classList.contains('is-ingedrukt')]));"
        )
        self.assertEqual(uit, [0, False])

    def test_lange_druk_laat_de_klik_aan_de_browser(self) -> None:
        # Geen eigen klik; komt de browser toch met een klik, dan gaat die gewoon door.
        self.assertEqual(_tik("tik(600); console.log(kliks);"), 1)

    def test_eigen_klik_wordt_niet_ingeslikt(self) -> None:
        uit = _tik(
            "stuur('pointerdown'); wacht(50); stuur('pointerup');"
            "var e = stuur('click', {isTrusted: false}); console.log(e.tegengehouden);"
        )
        self.assertIs(uit, False)

    def test_late_browserklik_wordt_niet_meer_ingeslikt(self) -> None:
        # Kwam de klik van de browser niet, dan mag een veel latere klik elders niet verdwijnen.
        uit = _tik(
            "stuur('pointerdown'); wacht(50); stuur('pointerup'); wacht(2000);"
            "var e = stuur('click'); console.log(e.tegengehouden);"
        )
        self.assertIs(uit, False)


@skipUnless(_NODE, "node ontbreekt")
class MandjeTellingTests(SimpleTestCase):
    def test_telling_per_product_zonder_alpine(self) -> None:
        uit = _cart(
            "var c = window.kassaCartMixin();"
            "c.orderLines = [{productId: 1, qty: 2}, {productId: 2, qty: 1}, {productId: 1, qty: 3}];"
            "console.log(JSON.stringify([c.qtyInCart(1), c.qtyInCart(2), c.qtyInCart(9)]));"
        )
        self.assertEqual(uit, [5, 1, 0])

    def test_een_telling_voor_alle_tegels(self) -> None:
        # Nep-Alpine: het effect draait bij aanmaken en daarna alleen als de test het aanroept.
        uit = _cart(
            "var effecten = [];"
            "window.Alpine = {effect: function (f) { effecten.push(f); f(); }, raw: function (x) { return x; }};"
            "var Alpine = window.Alpine;"
            "var c = window.kassaCartMixin();"
            "c.orderLines = [{productId: 1, qty: 2}];"
            "var a = [c.qtyInCart(1), c.qtyInCart(1), c.qtyInCart(2)];"
            "c.orderLines.push({productId: 2, qty: 4}); effecten[0]();"
            "console.log(JSON.stringify([effecten.length, a, c.qtyInCart(1), c.qtyInCart(2)]));"
        )
        self.assertEqual(uit, [1, [2, 2, 0], 2, 4])

    def test_bedragen_in_euro(self) -> None:
        uit = _cart(
            "var c = window.kassaCartMixin();"
            "console.log(JSON.stringify([c.formatPrice(2.5), c.formatPrice(0)]));"
        )
        assert isinstance(uit, list)
        self.assertEqual([str(s).replace("\u00a0", " ") for s in uit], ["€ 2,50", "€ 0,00"])


class UitklapvakTests(SimpleTestCase):
    def test_uitklapvak_alleen_in_de_dom_als_het_open_is(self) -> None:
        bron = '{% include "orders/_product_picker.html" with kassa_tegel=True %}'
        html = Template(bron).render(Context({}))
        vak = html.index('class="pos-tile-expanded"')
        self.assertIn('<template x-if="expandedProduct === p.id">', html[vak - 200 : vak])
        self.assertNotIn('x-show="expandedProduct === p.id"', html[vak - 50 : vak + 60])

    def test_geen_commentaar_in_de_tegels(self) -> None:
        # Een {# #} over twee regels is in Django geen commentaar en kwam als tekst in elke tegel.
        bron = '{% include "orders/_product_picker.html" with kassa_tegel=True %}'
        html = Template(bron).render(Context({}))
        self.assertNotIn("{#", html)
        self.assertNotIn("PLAN_KASSA", html)

    def test_kassa_laadt_tik_na_de_tegels(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertLess(shell.index("js/kassa/kassa_tegels.js"), shell.index("js/kassa/tik.js"))


# Een gewone knop (geen tegel): closest() vindt hem alleen met de knoppen-selector.
_KNOP = (
    "var knop = { classList: maakKlassen(), disabled: false, getAttribute: function () { return null; },"
    "             click: function () { kliks += 1; } };"
    "knop.closest = function (sel) { return sel.indexOf('.k-ptegel') >= 0 ? null : knop; };"
    "var k = function () { return knop.classList.contains('is-ingedrukt'); };"
)


@skipUnless(_NODE, "node ontbreekt")
class KnopTikTests(SimpleTestCase):
    """C16a (productowner 14 dec): een knop licht op in de taak van pointerdown, de klik blijft van de browser."""

    def test_knop_meteen_ingedrukt_en_na_het_loslaten_weer_uit(self) -> None:
        uit = _tik(
            _KNOP + "stuur('pointerdown', {target: knop}); var a = k();"
            "wacht(40); stuur('pointerup', {target: knop}); var b = k(); wacht(120);"
            "console.log(JSON.stringify([a, b, k()]));"
        )
        self.assertEqual(uit, [True, True, False])

    def test_knop_klik_blijft_van_de_browser(self) -> None:
        # Geen eigen klik en niets ingeslikt: precies één klik, die van de browser.
        uit = _tik(
            _KNOP
            + "stuur('pointerdown', {target: knop}); wacht(40); stuur('pointerup', {target: knop});"
            "frame(); wacht(0); stuur('click', {target: knop}); console.log(kliks);"
        )
        self.assertEqual(uit, 1)

    def test_uitgeschakelde_knop_licht_niet_op(self) -> None:
        uit = _tik(
            _KNOP + "knop.disabled = true; stuur('pointerdown', {target: knop}); console.log(k());"
        )
        self.assertIs(uit, False)

    def test_vegen_over_een_knop_zet_hem_uit(self) -> None:
        uit = _tik(
            _KNOP
            + "stuur('pointerdown', {target: knop}); stuur('pointermove', {target: knop, clientY: 80});"
            "console.log(k());"
        )
        self.assertIs(uit, False)

    def test_alleen_transform_en_opacity_op_de_handheld(self) -> None:
        css = re.sub(
            r"/\*.*?\*/", "", (_BASIS / "static/css/kassa/handheld_tik.css").read_text(), flags=re.S
        )
        self.assertEqual(css.split("@media (max-width: 640px)")[0].strip(), "")
        knopblok = css[css.index("button.is-ingedrukt") :].split("{", 1)[1].split("}", 1)[0]
        eigenschappen = set(re.findall(r"^\s*([a-z-]+):", knopblok, flags=re.M))
        self.assertEqual(eigenschappen, {"transform", "opacity", "transition"})
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertIn("css/kassa/handheld_tik.css", shell)


# Een tegel die zeker meteen op de bon gaat, met een nep-mandje dat bij elke klik één omhoog gaat.
_DIRECT = (
    "var gezet = []; var aantal = 0; var tafel = false;"
    "document.querySelector = function () { return tafel ? {} : null; };"
    "window.kassaTegelAantal = function (el, n) { gezet.push(n); };"
    "window.kassaTegelVul = function () {};"
    "var data = {p: {id: 7}, getQtyInLines: function () { return aantal; }};"
    "window.Alpine = {$data: function () { return data; }};"
    "tegel.click = function () { kliks += 1; aantal += 1; };"
    "function snel() { stuur('pointerdown'); frame(); wacht(40); stuur('pointerup'); frame(); wacht(0); }"
)


@skipUnless(_NODE, "node ontbreekt")
class BundelTests(SimpleTestCase):
    """C16b (productowner 14 dec): snel achter elkaar tikken blokkeert de volgende tik niet meer."""

    def test_eerste_tik_meteen_op_de_bon(self) -> None:
        self.assertEqual(_tik(_DIRECT + "snel(); console.log(kliks);"), 1)

    def test_snelle_volgende_tikken_wachten_en_gaan_samen_op_de_bon(self) -> None:
        uit = _tik(
            _DIRECT + "snel(); wacht(130); snel(); wacht(130); snel(); var a = kliks;"
            "wacht(250); console.log(JSON.stringify([a, kliks, gezet]));"
        )
        # Het cijfer loopt meteen op (1, 2, 3); de klikken van tik 2 en 3 komen samen na 250 ms rust.
        self.assertEqual(uit, [1, 3, [1, 2, 3]])

    def test_uiterlijk_na_900_ms_op_de_bon(self) -> None:
        uit = _tik(
            _DIRECT + "snel(); for (var i = 0; i < 8; i++) { wacht(130); snel(); }"
            "console.log(kliks);"
        )
        # Negen tikken om de ~170 ms: de rij gaat tussendoor op de bon, niet pas na het tikken.
        assert isinstance(uit, int)
        self.assertGreater(uit, 1)

    def test_knop_zet_de_rij_eerst_op_de_bon(self) -> None:
        """Misbruik: Afrekenen vlak na snel tikken mag geen regel missen."""
        uit = _tik(
            _DIRECT + _KNOP + "snel(); wacht(130); snel(); var a = kliks;"
            "stuur('pointerdown', {target: knop}); stuur('pointerup', {target: knop}); var b = kliks;"
            "console.log(JSON.stringify([a, b]));"
        )
        self.assertEqual(uit, [1, 2])

    def test_geen_bundel_bij_een_open_tafel(self) -> None:
        # Bij een tafel gaat elke tik apart naar de server.
        uit = _tik(_DIRECT + "tafel = true; snel(); wacht(130); snel(); console.log(kliks);")
        self.assertEqual(uit, 2)

    def test_uit_beeld_zet_de_rij_op_de_bon(self) -> None:
        uit = _tik(
            _DIRECT + "snel(); wacht(130); snel(); var a = kliks;"
            "document.hidden = true; (luisteraars.visibilitychange || []).forEach(function (f) { f(); });"
            "console.log(JSON.stringify([a, kliks]));"
        )
        self.assertEqual(uit, [1, 2])


@skipUnless(_NODE, "node ontbreekt")
class PopTests(SimpleTestCase):
    """C16c (productowner 14 dec): het aantal licht bij elke tik op en wordt even groter, zonder nieuwe laag."""

    _BADGE = (
        "var badge = {classList: maakKlassen()};"
        "tegel.querySelector = function () { return badge; };"
        "window.matchMedia = function () { return {matches: false}; };"
        "var p = function () { return badge.classList.contains('is-pop'); };"
    )

    def test_pop_bij_de_tik_en_na_180_ms_weer_weg(self) -> None:
        uit = _tik(
            _DIRECT
            + self._BADGE
            + "snel(); var a = p(); wacht(180); console.log(JSON.stringify([a, p()]));"
        )
        self.assertEqual(uit, [True, False])

    def test_elke_tik_opnieuw(self) -> None:
        # Bij het neerzetten op dezelfde tegel gaat de pop eerst uit, bij het loslaten weer aan.
        uit = _tik(
            _DIRECT + self._BADGE + "snel(); wacht(60); stuur('pointerdown'); var a = p();"
            "wacht(40); stuur('pointerup'); console.log(JSON.stringify([a, p()]));"
        )
        self.assertEqual(uit, [False, True])

    def test_geen_animatie_en_geen_overgang(self) -> None:
        bron = (_BASIS / "static/js/kassa/tik.js").read_text()
        pop = bron[bron.index("function pop(") : bron.index("function popUit(")]
        self.assertNotIn(".animate(", pop)
        css = re.sub(
            r"/\*.*?\*/", "", (_BASIS / "static/css/kassa/handheld_tik.css").read_text(), flags=re.S
        )
        blok = css[css.index(".is-pop {") :].split("}", 1)[0]
        self.assertNotIn("transition", blok)
        self.assertNotIn("animation", blok)

    def test_minder_beweging_geen_pop(self) -> None:
        uit = _tik(
            _DIRECT + self._BADGE + "window.matchMedia = function () { return {matches: true}; };"
            "snel(); console.log(p());"
        )
        self.assertIs(uit, False)


class GeenVerversenTests(SimpleTestCase):
    """C16d (productowner 14 dec): snel naar beneden vegen mag de kassa niet opnieuw laden."""

    def test_geen_trek_om_te_verversen_op_de_handheld(self) -> None:
        for naam in ("handheld_tik.css", "handheld_pin.css"):
            with self.subTest(naam=naam):
                css = re.sub(
                    r"/\*.*?\*/", "", (_BASIS / "static/css/kassa" / naam).read_text(), flags=re.S
                )
                binnen = css.split("@media (max-width: 640px)", 1)[1]
                self.assertIn("html { overscroll-behavior-y: none; }", binnen)
