/**
 * Bonprinters op de kassa (PLAN_BONPRINTERS C7, ADR-0024 Regel 6).
 *
 * Alpine-store 'bonprinter': elke 30 seconden de stand ophalen (/api/printstatus/), zodat
 * een storing zichtbaar is (papier op, soort zonder printer, geen printbrug). Printen breekt
 * nooit een verkoop; daarom staat het hier op het scherm in plaats van in een foutmelding.
 * Knoppen: "La open" (/api/la-open/) en "Bon printen" (/api/bon-printen/, per bestelling).
 * Een zaak zonder printers ziet niets: 'actief' blijft false.
 */
(function () {
    'use strict';

    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    var POLL_MS = 30000;
    var MELDING_MS = 4000;
    var LA_WACHT_MS = 20000;   // gelijk aan LA_GELDIG op de server: daarna gaat hij niet meer open

    function csrf() {
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    document.addEventListener('alpine:init', function () {
        window.Alpine.store('bonprinter', {
            actief: false,
            klantbon: 'vragen',
            kanLa: false,
            meldingen: [],
            bezig: false,
            gemeld: '',
            _gemeldTimer: null,

            init: function () {
                if (!window.fetch) return;
                var self = this;
                this.ververs();
                setInterval(function () { self.ververs(); }, POLL_MS);
            },

            ververs: function () {
                var self = this;
                fetch('/api/printstatus/', {
                    credentials: 'same-origin',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        if (!d) return;
                        self.actief = !!d.actief;
                        self.klantbon = d.klantbon || 'vragen';
                        self.kanLa = !!d.kan_la_open;
                        self.meldingen = d.meldingen || [];
                    })
                    .catch(function () { /* offline of uitgelogd: de vorige stand blijft */ });
            },

            /** Toont de knop "Bon printen" na afrekenen alleen als de zaak "vragen" kiest. */
            vraagBon: function (orderId) {
                return this.actief && this.klantbon === 'vragen' && !!orderId;
            },

            _meld: function (tekst, duur) {
                var self = this;
                this.gemeld = tekst;
                if (this._gemeldTimer) clearTimeout(this._gemeldTimer);
                this._gemeldTimer = setTimeout(function () { self.gemeld = ''; }, duur || MELDING_MS);
            },

            _post: function (url, body, gelukt) {
                if (this.bezig) return;
                this.bezig = true;
                var self = this;
                fetch(url, {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    body: JSON.stringify(body)
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        if (!d) {
                            self._meld(gettext('Printen lukte niet. Probeer het opnieuw.'));
                        } else if (d.meldingen && d.meldingen.length) {
                            self._meld(d.meldingen.join(' · '));
                        } else {
                            self._meld(gelukt);
                        }
                    })
                    .catch(function () {
                        self._meld(gettext('Printen lukte niet. Probeer het opnieuw.'));
                    })
                    .finally(function () { self.bezig = false; });
            },

            /** De verkochte cadeaubonnen van een verkoop nog een keer naar de printer. */
            cadeaubonPrinten: function (orderId) {
                if (!orderId) return;
                this._post('/api/cadeaubon/printen/', { order_id: orderId }, gettext('De cadeaubon gaat naar de printer.'));
            },

            bonPrinten: function (orderId) {
                if (!orderId) return;
                this._post('/api/bon-printen/', { order_id: orderId }, gettext('De bon gaat naar de printer.'));
            },

            /**
             * La open: pas "De la is open" als de printer de puls echt kreeg (productowner 30 nov).
             * Tot dan "Even wachten op de printer"; lukt het niet, dan zegt de kassa dat.
             */
            laOpen: function () {
                if (this.bezig) return;
                this.bezig = true;
                var self = this;
                var mislukt = function (naam) {
                    self._meld(naam
                        ? gettext('De kassalade ging niet open: printer %(naam)s reageert niet.').split('%(naam)s').join(naam)
                        : gettext('De kassalade ging niet open. Probeer het opnieuw.'));
                    self.bezig = false;
                };
                fetch('/api/la-open/', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    body: '{}'
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        if (!d) return mislukt('');
                        if (d.meldingen && d.meldingen.length) {
                            self._meld(d.meldingen.join(' · '));
                            self.bezig = false;
                            return;
                        }
                        if (!d.jobs || !d.jobs.length) return mislukt('');
                        self._meld(gettext('Even wachten op de printer…'), LA_WACHT_MS);
                        self._volgLa(d.jobs[0], Date.now(), mislukt);
                    })
                    .catch(function () { mislukt(''); });
            },

            _volgLa: function (id, start, mislukt) {
                var self = this;
                fetch('/api/printopdracht/' + id + '/', {
                    credentials: 'same-origin',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        if (d && d.status === 'geprint') {
                            self._meld(gettext('De kassalade is open.'));
                            self.bezig = false;
                        } else if (d && d.status === 'fout') {
                            mislukt(d.printer);
                        } else if (Date.now() - start > LA_WACHT_MS) {
                            mislukt(d ? d.printer : '');
                        } else {
                            setTimeout(function () { self._volgLa(id, start, mislukt); }, 700);
                        }
                    })
                    .catch(function () { mislukt(''); });
            }
        });
    });
})();
