/**
 * Eén productbron voor alle kiezers op de kassa (PLAN_KASSA_HANDHELD COMMIT_4 en COMMIT_9).
 *
 * Verkoop en Bestelling haalden elk dezelfde productlijst (500 producten) en categorieën op. De
 * bron haalt elke URL één keer en geeft alle kiezers hetzelfde antwoord. De sleutel is de volle
 * URL: prijscategorie en paginagrootte zitten erin, en de kassa draait per zaak op een eigen host,
 * dus een andere zaak of prijscategorie krijgt nooit een lijst van een vorige. Zoekopdrachten gaan
 * er niet door (elke zoekterm is vers).
 *
 * Direct open (COMMIT_9): staat offline kassa aan (`data-offline-kassa` op de body), dan geeft de
 * bron eerst de kopie die de service worker bewaarde en ververst hij op de achtergrond. Is het
 * verse antwoord anders, dan krijgen de kiezers het via `opVers(fn)`. Mislukt het verversen, dan
 * blijft de kopie staan en meldt de offline-balk van wanneer ze is; bij `online` en bij terugkomen
 * in beeld probeert de bron het vanzelf opnieuw. De Cache API is per host, dus per zaak.
 * Prijzen op de server blijven leidend bij afrekenen.
 *
 * Gebruik: `productPicker({ productbron: window.kassaProductbron, ... })`. Na een wissel van
 * prijscategorie vraagt de kiezer `haal(url, true)`: vers, maar één keer voor alle kiezers samen.
 * `wis()` gooit alles weg.
 */
(function () {
    'use strict';

    var STEMPEL = 'X-MF-Bewaard';
    var MAX_LEEFTIJD_MS = 7 * 24 * 60 * 60 * 1000;
    var RUST_MS = 30000;

    var antwoorden = {};
    var gehaald = {};
    var teksten = {};
    var luisteraars = [];
    var laatsteRonde = 0;

    function metKopie() {
        var body = document.body;
        return !!(window.caches && body && body.getAttribute('data-offline-kassa') === '1');
    }

    function meldKopie(bewaard) {
        if (typeof window.dispatchEvent !== 'function' || typeof CustomEvent !== 'function') return;
        window.dispatchEvent(new CustomEvent('mf-offline-kopie', { detail: { bewaard: bewaard } }));
    }

    function vanNetwerk(url) {
        return fetch(url, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            credentials: 'same-origin'
        }).then(function (r) {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.text();
        });
    }

    // De kopie van de service worker, alleen met een stempel en jonger dan zeven dagen.
    function uitKopie(url) {
        if (!metKopie()) return Promise.resolve(null);
        return window.caches.match(url, { ignoreVary: true }).then(function (r) {
            var bewaard = r ? Number(r.headers.get(STEMPEL) || 0) : 0;
            if (!bewaard || Date.now() - bewaard > MAX_LEEFTIJD_MS) return null;
            return r.text().then(function (tekst) { return { tekst: tekst, bewaard: bewaard }; });
        }).catch(function () { return null; });
    }

    // Vers antwoord binnen: alleen als het anders is dan wat de kiezers hebben, krijgen zij het.
    function vervang(url, tekst) {
        if (teksten[url] === tekst) return;
        teksten[url] = tekst;
        var data = JSON.parse(tekst);
        antwoorden[url] = Promise.resolve(data);
        luisteraars.forEach(function (fn) { fn(url, data); });
    }

    function haal(url, vers) {
        // vers: opnieuw halen (prijscategorie gewisseld), tenzij een andere kiezer dat net deed.
        if (vers && antwoorden[url] && Date.now() - gehaald[url] > 1500) delete antwoorden[url];
        if (!antwoorden[url]) {
            gehaald[url] = Date.now();
            var netwerk = vanNetwerk(url);
            antwoorden[url] = (vers ? Promise.resolve(null) : uitKopie(url)).then(function (kopie) {
                if (!kopie) {
                    return netwerk.then(function (tekst) { teksten[url] = tekst; return JSON.parse(tekst); });
                }
                teksten[url] = kopie.tekst;
                netwerk.then(function (tekst) { vervang(url, tekst); }, function () { meldKopie(kopie.bewaard); });
                return JSON.parse(kopie.tekst);
            });
            // Mislukt zonder kopie: niet bewaren; de volgende kiezer of de herstelronde probeert opnieuw.
            antwoorden[url].catch(function () { delete antwoorden[url]; });
        }
        // Elke kiezer in een eigen taak: samen bouwen gaf één lange blokkade op de handheld.
        return antwoorden[url].then(function (data) {
            return new Promise(function (klaar) { setTimeout(function () { klaar(data); }, 0); });
        });
    }

    // Herstel na een hapering: alle bekende URL's opnieuw; de kiezers krijgen wat veranderd is.
    function ververs(altijd) {
        if (!altijd && Date.now() - laatsteRonde < RUST_MS) return Promise.resolve();
        laatsteRonde = Date.now();
        return Promise.all(Object.keys(gehaald).map(function (url) {
            return vanNetwerk(url).then(function (tekst) {
                vervang(url, tekst);
                meldKopie(null);
            }, function () {});
        }));
    }

    if (typeof window.addEventListener === 'function') {
        window.addEventListener('online', function () { ververs(true); });
    }
    if (typeof document.addEventListener === 'function') {
        document.addEventListener('visibilitychange', function () {
            if (document.visibilityState === 'visible') ververs(false);
        });
    }

    window.kassaProductbron = {
        haal: haal,
        ververs: ververs,
        opVers: function (fn) { luisteraars.push(fn); },
        wis: function () { antwoorden = {}; teksten = {}; }
    };
})();
