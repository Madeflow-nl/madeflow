/**
 * Kassa offline afrekenen: wachtrij voor verkopen die nog niet bij MadeFlow zijn.
 *
 * Aan als <body data-offline-kassa="1">. Lukt afrekenen (contant of pin zonder
 * terminal) niet door een netwerkfout, dan zet verkoop.js de verkoop hier in.
 * De wachtrij staat in localStorage van dit apparaat en wordt doorgestuurd via
 * het gewone /api/checkout/ met dezelfde idempotency-key, zodat een verkoop die
 * toch al binnen was niet dubbel geboekt wordt.
 *
 * Toestanden per verkoop: wacht (nog versturen), probleem (server weigerde, de
 * kassier moet kijken). Een netwerkfout of verlopen sessie laat alles staan.
 * Browser-baseline: Safari 14 (ES5). Zie docs/features/kassa-offline-afrekenen.md.
 */
(function () {
    'use strict';

    var body = document.body;
    if (!body || body.getAttribute('data-offline-kassa') !== '1') {
        window.kassaWachtrij = null;
        return;
    }

    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var ngettext = window.django && typeof django.ngettext === 'function'
        ? django.ngettext
        : function (een, meer, n) { return n === 1 ? een : meer; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    var SLEUTEL = 'mf-kassa-wachtrij-v1';
    var INTERVAL_MS = 20000;
    var bezig = false;
    var verbindingWeg = false;
    // Waarom de laatste poging stopte: '' (niets), 'uitgelogd' of 'server'.
    var reden = '';

    function lees() {
        try {
            var ruw = window.localStorage.getItem(SLEUTEL);
            var lijst = ruw ? JSON.parse(ruw) : [];
            return Array.isArray(lijst) ? lijst : [];
        } catch (e) {
            return [];
        }
    }

    function schrijf(lijst) {
        try {
            window.localStorage.setItem(SLEUTEL, JSON.stringify(lijst));
            return true;
        } catch (e) {
            return false;
        }
    }

    function csrf() {
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? m[1] : '';
    }

    function tel(status) {
        var lijst = lees();
        var n = 0;
        for (var i = 0; i < lijst.length; i++) {
            if (lijst[i].status === status) n++;
        }
        return n;
    }

    function toon() {
        var el = document.getElementById('kassa-wachtrij');
        if (!el) return;
        var wacht = tel('wacht');
        var probleem = tel('probleem');
        var tekst = '';
        if (wacht) {
            if (reden === 'uitgelogd') {
                tekst = zin(ngettext(
                    '%(aantal)s verkoop wacht: de kassa is uitgelogd. Herlaad de kassa en voer je PIN in, dan gaan ze vanzelf door.',
                    '%(aantal)s verkopen wachten: de kassa is uitgelogd. Herlaad de kassa en voer je PIN in, dan gaan ze vanzelf door.',
                    wacht
                ), { aantal: wacht });
            } else if (reden === 'server') {
                tekst = zin(ngettext(
                    '%(aantal)s verkoop wacht: MadeFlow geeft even een fout. Ze gaan vanzelf door; blijft dit staan, bel MadeFlow.',
                    '%(aantal)s verkopen wachten: MadeFlow geeft even een fout. Ze gaan vanzelf door; blijft dit staan, bel MadeFlow.',
                    wacht
                ), { aantal: wacht });
            } else {
                tekst = zin(ngettext(
                    '%(aantal)s verkoop wacht op verbinding met MadeFlow.',
                    '%(aantal)s verkopen wachten op verbinding met MadeFlow.',
                    wacht
                ), { aantal: wacht });
            }
        }
        if (probleem) {
            tekst += (tekst ? ' ' : '') + zin(ngettext(
                '%(aantal)s offline verkoop is geweigerd, kijk in Geschiedenis of bel MadeFlow.',
                '%(aantal)s offline verkopen zijn geweigerd, kijk in Geschiedenis of bel MadeFlow.',
                probleem
            ), { aantal: probleem });
        }
        el.textContent = tekst;
        el.hidden = !tekst;
        el.classList.toggle('is-probleem', probleem > 0 || (wacht > 0 && reden === 'uitgelogd'));
    }

    function voegToe(payload) {
        var lijst = lees();
        lijst.push({
            payload: payload,
            status: 'wacht',
            bewaard_op: new Date().toISOString(),
            fout: ''
        });
        var gelukt = schrijf(lijst);
        toon();
        return gelukt;
    }

    function zetStatus(sleutel, status, fout) {
        var lijst = lees();
        var nieuw = [];
        for (var i = 0; i < lijst.length; i++) {
            var item = lijst[i];
            if (item.payload && item.payload.idempotency_key === sleutel) {
                if (status === 'klaar') continue;
                item.status = status;
                item.fout = fout || '';
            }
            nieuw.push(item);
        }
        schrijf(nieuw);
    }

    function stuurEen(item) {
        return fetch('/api/checkout/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrf(),
                'X-Requested-With': 'XMLHttpRequest'
            },
            credentials: 'same-origin',
            redirect: 'manual',
            body: JSON.stringify(item.payload)
        }).then(function (r) {
            if (r.ok) {
                reden = '';
                zetStatus(item.payload.idempotency_key, 'klaar');
                return 'klaar';
            }
            if (r.status === 400) {
                reden = '';
                return r.json().then(function (d) {
                    var fout = d && typeof d.detail === 'string' ? d.detail : JSON.stringify(d);
                    zetStatus(item.payload.idempotency_key, 'probleem', fout);
                    return 'probleem';
                }, function () {
                    zetStatus(item.payload.idempotency_key, 'probleem', 'Onbekende fout');
                    return 'probleem';
                });
            }
            // Uitgelogd (redirect naar login, 401/403) of serverfout: later opnieuw,
            // met een melding die zegt wat er aan de hand is.
            reden = (r.type === 'opaqueredirect' || r.status === 401 || r.status === 403)
                ? 'uitgelogd' : 'server';
            return 'stop';
        });
    }

    function verstuur() {
        if (bezig) return Promise.resolve();
        var wachtend = lees().filter(function (i) { return i.status === 'wacht'; });
        if (!wachtend.length) {
            toon();
            return Promise.resolve();
        }
        bezig = true;
        var index = 0;
        function volgende() {
            if (index >= wachtend.length) return Promise.resolve();
            var item = wachtend[index++];
            return stuurEen(item).then(function (uitkomst) {
                verbindingWeg = false;
                if (uitkomst === 'stop') return null;
                return volgende();
            });
        }
        return volgende().catch(function () {
            verbindingWeg = true;
            reden = '';
        }).then(function () {
            bezig = false;
            toon();
        });
    }

    window.kassaWachtrij = {
        voegToe: voegToe,
        verstuur: verstuur,
        aantalWachtend: function () { return tel('wacht'); },
        meldVerbindingWeg: function () { verbindingWeg = true; },
        isVerbindingWeg: function () { return verbindingWeg || navigator.onLine === false; }
    };

    window.addEventListener('online', function () { verstuur(); });
    setInterval(function () {
        if (tel('wacht')) verstuur();
    }, INTERVAL_MS);
    document.addEventListener('DOMContentLoaded', function () {
        toon();
        verstuur();
    });
    toon();
})();
