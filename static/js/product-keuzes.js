/**
 * Kaart Keuzelijsten in het productformulier (PLAN_KEUZELIJSTEN COMMIT_19, ADR-0025).
 *
 * Alpine-component 'productKeuzes', genest in het productformulier: leest `product` en `isNew`
 * uit de omliggende scope. Koppelt gedeelde keuzelijsten aan dit product via
 * /api/products/manage/<id>/keuzelijsten/. De eigen lijst "Opties" van het product blijft in de
 * optiekaart; die staat hier niet nog een keer. Regels (min/max, zaak) toetst de server.
 */
(function () {
    'use strict';

    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function csrf() {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var m = document.cookie.match(/csrftoken=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }

    function verzoek(methode, url, body) {
        var opties = {
            method: methode,
            credentials: 'same-origin',
            headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'XMLHttpRequest' }
        };
        if (body !== undefined) {
            opties.headers['Content-Type'] = 'application/json';
            opties.body = JSON.stringify(body);
        }
        return fetch(url, opties).then(function (r) {
            if (r.status === 204) return null;
            return r.json().then(function (d) {
                if (!r.ok) {
                    var detail = d && (d.detail || d.min || d.max);
                    throw new Error(detail ? [].concat(detail).join(' ') : gettext('Opslaan lukte niet.'));
                }
                return d;
            });
        });
    }

    window.productKeuzes = function () {
        return {
            koppelingen: [],
            lijsten: [],
            nieuweLijst: '',
            melding: '',

            _url: function () {
                return '/api/products/manage/' + this.product.id + '/keuzelijsten/';
            },

            laad: function () {
                if (this.isNew || !this.product.id) return;
                var self = this;
                Promise.all([verzoek('GET', this._url()), verzoek('GET', '/api/keuzelijsten/')])
                    .then(function (r) {
                        // De eigen lijst "Opties" staat al in de optiekaart.
                        self.koppelingen = (r[0] || []).filter(function (k) { return !k.eigen; });
                        self.lijsten = (r[1] || []).filter(function (l) { return !l.eigen_product; });
                    })
                    .catch(function (e) { self.melding = e.message; });
            },

            vrij: function () {
                var bezet = this.koppelingen.map(function (k) { return k.lijst; });
                return this.lijsten.filter(function (l) { return bezet.indexOf(l.id) === -1; });
            },

            koppel: function () {
                if (!this.nieuweLijst) return;
                var self = this;
                verzoek('POST', this._url(), { lijst: this.nieuweLijst, min: 0, max: 1 })
                    .then(function (k) { self.koppelingen.push(k); self.nieuweLijst = ''; self.melding = ''; })
                    .catch(function (e) { self.melding = e.message; });
            },

            bewaar: function (k) {
                var self = this;
                verzoek('PATCH', this._url() + k.id + '/', {
                    min: k.min,
                    max: k.max,
                    herhaling_mag: !!k.herhaling_mag,
                    op_klantbon: !!k.op_klantbon,
                    niet_aan_balie: !!k.niet_aan_balie
                })
                    .then(function () { self.melding = ''; })
                    .catch(function (e) { self.melding = e.message; });
            },

            ontkoppel: function (k) {
                var self = this;
                verzoek('DELETE', this._url() + k.id + '/')
                    .then(function () {
                        self.koppelingen = self.koppelingen.filter(function (x) { return x.id !== k.id; });
                    })
                    .catch(function (e) { self.melding = e.message; });
            }
        };
    };
})();
