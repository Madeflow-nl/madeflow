/**
 * Orders › Facturen: een open factuur aan de kassa betalen, contant of pin, in delen kan
 * (PLAN_KASSA_GEMENGD_BETALEN COMMIT_9). Server: kassa/services/factuur_betalen.py.
 * Leeg bedrag betaalt het hele openstaande bedrag.
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
(function () {
    'use strict';

    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var interpolate = window.interpolate || function (fmt, obj) {
        return fmt.replace(/%\((\w+)\)s/g, function (_m, k) { return obj[k]; });
    };

    function centen(tekst) {
        var t = String(tekst || '').replace(',', '.');
        var n = Math.round(parseFloat(t) * 100);
        return isNaN(n) ? 0 : n;
    }

    function uuid() {
        if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
        return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
            var r = (Math.random() * 16) | 0;
            return (c === 'x' ? r : ((r & 0x3) | 0x8)).toString(16);
        });
    }

    function csrf() {
        var m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function melding(soort, tekst) {
        if (window.showToast) window.showToast(soort, tekst);
    }

    window.kassaFacturen = function () {
        return {
            zoekterm: '',
            facturen: [],
            gezocht: false,
            gekozen: null,
            bedrag: '',
            bezig: false,
            sleutel: '',

            /** De zoekbalk van Orders zoekt hier ook (gedeelde store, zoals Afhalen). */
            init: function () {
                var self = this;
                if (!window.Alpine || !Alpine.store('kassaOrders')) return;
                this.$watch('$store.kassaOrders.search', function (v) {
                    self.zoekterm = v || '';
                    self.zoek();
                });
            },

            toon: function () {
                var self = this;
                this.$nextTick(function () { if (self.$refs.zoekveld) self.$refs.zoekveld.focus(); });
                if (this.zoekterm) this.zoek();
            },

            zoek: function () {
                var self = this;
                var term = String(this.zoekterm || '').trim();
                if (term.length < 2) { this.facturen = []; this.gezocht = false; return; }
                fetch('/api/factuur/zoeken/?q=' + encodeURIComponent(term), {
                    credentials: 'same-origin',
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                }).then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        if (term !== String(self.zoekterm || '').trim()) return;
                        self.facturen = d ? d.facturen : [];
                        self.gezocht = true;
                    })
                    .catch(function () { melding('error', gettext('Netwerkfout, probeer opnieuw.')); });
            },

            euro: function (bedrag) {
                return '€ ' + Number(bedrag || 0).toFixed(2).replace('.', ',');
            },

            open: function (factuur) {
                this.gekozen = factuur;
                this.bedrag = '';
                this.sleutel = uuid();
            },

            sluit: function () {
                if (!this.bezig) this.gekozen = null;
            },

            toets: function (k) {
                var b = String(this.bedrag || '');
                if (k === 'back') this.bedrag = b.slice(0, -1);
                else if (k === ',') { if (b.indexOf(',') < 0) this.bedrag = (b || '0') + ','; }
                else if (!/,\d\d$/.test(b) && b.length < 8) this.bedrag = b + k;
            },

            /** Leeg = alles; anders meer dan nul en niet boven het openstaande bedrag. */
            geldig: function () {
                if (this.bezig || !this.gekozen) return false;
                if (!this.bedrag) return true;
                var deel = centen(this.bedrag);
                return deel > 0 && deel <= centen(this.gekozen.te_betalen);
            },

            betaal: function (methode) {
                var self = this;
                var body = {
                    invoice_id: this.gekozen.id,
                    methode: methode,
                    idempotency_key: this.sleutel
                };
                if (this.bedrag) body.bedrag = (centen(this.bedrag) / 100).toFixed(2);
                this.bezig = true;
                fetch('/api/factuur/betalen/', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
                    body: JSON.stringify(body)
                }).then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                }).then(function (res) {
                    self.bezig = false;
                    if (!res.ok) {
                        melding('error', String(res.data.detail || gettext('Betalen lukte niet.')));
                        return;
                    }
                    if (res.data.voldaan) {
                        melding('success', interpolate(gettext('Factuur %(nummer)s is betaald.'),
                            { nummer: res.data.nummer }, true));
                        self.gekozen = null;
                    } else {
                        self.gekozen.te_betalen = res.data.te_betalen;
                        self.bedrag = '';
                        self.sleutel = uuid();
                    }
                    self.zoek();
                }).catch(function () {
                    self.bezig = false;
                    melding('error', gettext('Netwerkfout, probeer opnieuw.'));
                });
            }
        };
    };
})();
