/**
 * Kassa: verlopen sessie herkennen en naar het pin-scherm sturen.
 *
 * Is de sessie op de server weg, dan stuurt elk kassa-verzoek door naar /login/ en
 * vandaar naar /pin/unlock/. De controllers verwachten JSON en kregen die inlogpagina:
 * een lege productlijst en "Netwerkfout" bij afrekenen, terwijl het scherm gewoon bleef
 * staan (Korenschoof, 21 nov 2026). Dit script kijkt naar elk antwoord van de eigen server en
 * stuurt bij zo'n doorverwijzing de kassa naar het pin-scherm. Het mandje en de
 * offline-wachtrij staan in localStorage en overleven dat.
 *
 * Laadt als eerste script, vóór de controllers. Browser-baseline: Safari 14 (ES5).
 */
(function () {
    'use strict';

    if (typeof window.fetch !== 'function') {
        return;
    }

    var LOCK_URL = '/pin/unlock/';
    var SESSIE_WEG = ['/login/', '/pin/'];
    var origineleFetch = window.fetch;
    var onderweg = false;

    function eigenServer(input) {
        var adres = typeof input === 'string' ? input : (input && input.url) || '';
        try {
            return new URL(adres, window.location.href).origin === window.location.origin;
        } catch (e) {
            return false;
        }
    }

    function sessieWeg(response) {
        // redirect: 'manual' (de offline-wachtrij): een doorverwijzing komt als
        // 'opaqueredirect' terug. De kassa-API verwijst alleen door naar de login.
        if (response.type === 'opaqueredirect') {
            return true;
        }
        if (!response.redirected || !response.url) {
            return false;
        }
        var pad;
        try {
            pad = new URL(response.url).pathname;
        } catch (e) {
            return false;
        }
        for (var i = 0; i < SESSIE_WEG.length; i++) {
            if (pad.indexOf(SESSIE_WEG[i]) === 0) {
                return true;
            }
        }
        return false;
    }

    function naarPinScherm() {
        if (onderweg) {
            return;
        }
        onderweg = true;
        window.location.href = LOCK_URL;
    }

    window.fetch = function (input) {
        var eigen = eigenServer(input);
        return origineleFetch.apply(this, arguments).then(function (response) {
            if (eigen && sessieWeg(response)) {
                naarPinScherm();
            }
            return response;
        });
    };

    // Eerste tik na verlopen sessie = meteen naar het pin-scherm (productowner, 21 nov 2026).
    // Producten aantikken gaat niet langs de server, dus zonder deze check merkte de
    // kassa het pas bij afrekenen. Kleine GET, hooguit eens per CHECK_MS; een
    // netwerkfout doet niets (offline afrekenen blijft werken). De fetch hierboven is
    // ingepakt, dus een doorverwijzing stuurt vanzelf naar het pin-scherm.
    var CHECK_URL = '/api/sessie/';
    var CHECK_MS = 3000;
    var laatsteCheck = 0;

    function controleer() {
        var nu = Date.now();
        if (onderweg || nu - laatsteCheck < CHECK_MS) {
            return;
        }
        laatsteCheck = nu;
        window.fetch(CHECK_URL, {
            credentials: 'same-origin',
            redirect: 'manual',
            cache: 'no-store',
            headers: { 'X-Requested-With': 'XMLHttpRequest' }
        }).catch(function () { /* geen verbinding: offline-pad blijft werken */ });
    }

    document.addEventListener('pointerdown', controleer, true);
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) {
            controleer();
        }
    });

    window.kassaSessie = { sessieWeg: sessieWeg, naarPinScherm: naarPinScherm, controleer: controleer };
})();
