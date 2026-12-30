"""Direct open en zelfherstel na een wifi-hapering (PLAN_KASSA_HANDHELD COMMIT_9).

De productbron (static/js/kassa/productbron.js) toont eerst de kopie van de service worker en
ververst op de achtergrond; mislukt dat, dan blijft de kopie staan en probeert de bron het
opnieuw bij `online` en bij terugkomen in beeld. De service worker krijgt per release een
eigen versie, zodat een release nooit oude statische bestanden of prijzen laat staan.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

from core import views_offline

_BASIS = Path(settings.BASE_DIR)
_NODE = shutil.which("node")
_DAG_MS = 24 * 60 * 60 * 1000

# Nep-browser: body met of zonder offline kassa, een Cache API met één kopie en een
# netwerk dat de test zelf laat slagen, falen of hangen.
_KADER = """
var luister = {}, gemeld = [];
var window = {
  addEventListener: function (n, f) { luister[n] = f; },
  dispatchEvent: function (e) { gemeld.push(e.detail.bewaard); }
};
function CustomEvent(n, o) { this.type = n; this.detail = o.detail; }
var django = undefined; var gettext = function (s) { return s; };
var zichtbaar = 'visible';
var document = {
  body: {getAttribute: function (n) { return n === 'data-offline-kassa' ? %(gate)s : null; }},
  addEventListener: function (n, f) { luister['doc:' + n] = f; },
  get visibilityState() { return zichtbaar; }
};
var lijst = function (naam) { return JSON.stringify({products: [{id: 1, name: naam, categories: []}], page: 1}); };
var kopieTekst = %(kopie)s, kopieOp = Date.now() - %(leeftijd)s;
var gevraagd = [];
window.caches = {match: function (url) {
  gevraagd.push(url);
  if (kopieTekst === null) return Promise.resolve(undefined);
  return Promise.resolve({
    headers: {get: function () { return String(kopieOp); }},
    text: function () { return Promise.resolve(kopieTekst); }
  });
}};
var netwerk = 'ok', versTekst = lijst('Vers'), geteld = 0;
var fetch = function () {
  geteld++;
  if (netwerk === 'hangt') return new Promise(function () {});
  if (netwerk === 'weg') return Promise.reject(new Error('offline'));
  return Promise.resolve({ok: true, text: function () { return Promise.resolve(versTekst); }});
};
var URL_P = '/orders/api/picker-products/?search=&page=1&page_size=500&price_category=retail';
%(bron)s
var bron = window.kassaProductbron, vers = [];
bron.opVers(function (url, data) { vers.push(data.products[0].name); });
function naam(d) { return d.products[0].name; }
function klaar(uit) { setTimeout(function () { console.log(JSON.stringify(uit)); }, 20); }
%(script)s
"""


def _draai(
    script: str, *, gate: bool = True, kopie: str | None = "Bewaard", leeftijd: int = 0
) -> object:
    code = _KADER % {
        "gate": "'1'" if gate else "null",
        "kopie": f"lijst({json.dumps(kopie)})" if kopie else "null",
        "leeftijd": leeftijd,
        "bron": (_BASIS / "static/js/kassa/productbron.js").read_text(),
        "script": script,
    }
    uit = subprocess.run(  # noqa: S603
        [str(_NODE), "-e", code], capture_output=True, text=True, timeout=30, check=True
    )
    return json.loads(uit.stdout)


@skipUnless(_NODE, "node ontbreekt")
class DirectOpenTests(SimpleTestCase):
    def test_bewaarde_lijst_meteen_ook_als_het_netwerk_hangt(self) -> None:
        uit = _draai("netwerk = 'hangt'; bron.haal(URL_P).then(function (d) { klaar(naam(d)); });")
        self.assertEqual(uit, "Bewaard")

    def test_andere_verse_lijst_gaat_naar_de_kiezers(self) -> None:
        uit = _draai(
            "bron.haal(URL_P).then(function (d) { setTimeout(function () {"
            " bron.haal(URL_P).then(function (d2) { klaar({eerst: naam(d), vers: vers, nu: naam(d2)}); });"
            " }, 5); });"
        )
        self.assertEqual(uit, {"eerst": "Bewaard", "vers": ["Vers"], "nu": "Vers"})

    def test_zelfde_verse_lijst_bouwt_niet_opnieuw(self) -> None:
        uit = _draai(
            "versTekst = lijst('Bewaard'); bron.haal(URL_P).then(function () { klaar({vers: vers}); });"
        )
        self.assertEqual(uit, {"vers": []})

    def test_mislukt_verversen_houdt_kopie_en_meldt_stand(self) -> None:
        uit = _draai(
            "netwerk = 'weg'; bron.haal(URL_P).then(function (d) {"
            " klaar({lijst: naam(d), gemeld: gemeld.length === 1 && gemeld[0] === kopieOp}); });"
        )
        self.assertEqual(uit, {"lijst": "Bewaard", "gemeld": True})

    def test_zonder_kopie_herstelt_bij_online(self) -> None:
        # 10 dec: lege kassa na een hapering. Nu vult de kiezer zich vanzelf als de wifi terugkomt.
        uit = _draai(
            "netwerk = 'weg'; bron.haal(URL_P).catch(function () {"
            " netwerk = 'ok'; luister.online();"
            " setTimeout(function () { klaar({vers: vers, gemeld: gemeld}); }, 5); });",
            kopie=None,
        )
        self.assertEqual(uit, {"vers": ["Vers"], "gemeld": [None]})

    def test_terug_in_beeld_ververst_hooguit_eens_per_halve_minuut(self) -> None:
        uit = _draai(
            "bron.haal(URL_P).then(function () { setTimeout(function () {"
            " var voor = geteld; luister['doc:visibilitychange'](); luister['doc:visibilitychange']();"
            " zichtbaar = 'hidden'; luister['doc:visibilitychange']();"
            " klaar({extra: geteld - voor}); }, 5); });"
        )
        self.assertEqual(uit, {"extra": 1})

    def test_zonder_offline_kassa_nooit_uit_de_kopie(self) -> None:
        # Misbruik: gate uit (of uitgezet) betekent geen bewaarde lijst, ook niet als er nog een staat.
        uit = _draai(
            "bron.haal(URL_P).then(function (d) { klaar({lijst: naam(d), gevraagd: gevraagd.length}); });",
            gate=False,
        )
        self.assertEqual(uit, {"lijst": "Vers", "gevraagd": 0})

    def test_kopie_ouder_dan_zeven_dagen_telt_niet(self) -> None:
        uit = _draai(
            "netwerk = 'hangt'; var uit = 'hangt';"
            " bron.haal(URL_P).then(function (d) { uit = naam(d); });"
            " setTimeout(function () { klaar(uit); }, 5);",
            leeftijd=8 * _DAG_MS,
        )
        self.assertEqual(uit, "hangt")

    def test_prijscategorie_wissel_gaat_langs_de_kopie(self) -> None:
        # Misbruik: na een klantwissel nooit een bewaarde lijst met de prijzen van een andere categorie.
        uit = _draai(
            "bron.haal(URL_P, true).then(function (d) { klaar({lijst: naam(d), gevraagd: gevraagd.length}); });"
        )
        self.assertEqual(uit, {"lijst": "Vers", "gevraagd": 0})


class ServiceWorkerVersieTests(SimpleTestCase):
    def test_versie_volgt_de_release(self) -> None:
        # Een release wist de caches van de vorige: shell, statische bestanden en productlijst.
        with mock.patch.object(views_offline, "_release", return_value="2.300.0"):
            a = views_offline.offline_sw_versie()
        with mock.patch.object(views_offline, "_release", return_value="2.301.0"):
            b = views_offline.offline_sw_versie()
        self.assertNotEqual(a, b)
        self.assertTrue(a.endswith("-2.300.0"))

    def test_release_komt_uit_version(self) -> None:
        versie = (_BASIS / "VERSION").read_text().strip()
        self.assertEqual(
            views_offline.offline_sw_versie(), f"{views_offline.OFFLINE_SW_VERSIE}-{versie}"
        )

    def test_kassa_shell_wacht_kort_backoffice_niet(self) -> None:
        kassa = render_to_string("backoffice/offline/sw.js", {"versie": "x", "kassa": True})
        backoffice = render_to_string("backoffice/offline/sw.js", {"versie": "x", "kassa": False})
        self.assertIn("const NAVIGATIE_GEDULD_MS = 1500;", kassa)
        self.assertIn("const NAVIGATIE_GEDULD_MS = NETWERK_GEDULD_MS;", backoffice)
        # De cache-sleutel is het verzoek zelf (volle URL met host): per zaak een eigen kopie.
        self.assertIn("cache.put(request,", kassa)
