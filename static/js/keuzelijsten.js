/**
 * Tab Keuzelijsten op de productenpagina (PLAN_KEUZELIJSTEN COMMIT_18, ADR-0025).
 *
 * Alpine-component 'keuzelijstenBeheer': laadt de lijsten één keer zodra de tab opent
 * (event 'keuzelijsten-open'), en praat met /api/keuzelijsten/. De regels (zaak, gekoppelde
 * lijst niet verwijderen) staan op de server; hier alleen tonen en de melding doorgeven.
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
                    var tekst = d && d.detail ? [].concat(d.detail).join(' ') : gettext('Opslaan lukte niet.');
                    throw new Error(tekst);
                }
                return d;
            });
        });
    }

    window.keuzelijstenBeheer = function () {
        return {
            lijsten: [],
            geladen: false,
            bezig: false,
            melding: '',
            bewerkId: null,
            bewerkWaarde: '',
            keuze: null,
            _lijstVanKeuze: null,

            laad: function (opnieuw) {
                if (this.geladen && !opnieuw) return;
                var self = this;
                this.bezig = !this.geladen;
                verzoek('GET', '/api/keuzelijsten/')
                    .then(function (d) { self.lijsten = d || []; self.geladen = true; })
                    .catch(function (e) { self.melding = e.message; })
                    .finally(function () { self.bezig = false; });
            },

            _fout: function (e) { this.melding = e.message; },

            /** De kleurkiezer kent geen "leeg"; zonder kleur toont hij wit. */
            kleurVoorKiezer: function (keuze) {
                return keuze.kleur || '#ffffff';
            },

            /** Naam van de keuze, met het getal erachter als dat er is. */
            keuzeNaam: function (keuze) {
                var tekst = keuze.name;
                if (keuze.getal !== null && keuze.getal !== undefined && keuze.getal !== '') {
                    tekst += ' (' + keuze.getal + ')';
                }
                return tekst;
            },

            /**
             * Alleen weergave: de meerprijs als bedrag (NL-23a), met plusteken; een minprijs heeft
             * zijn eigen minteken. Leeg als er geen meerprijs is.
             */
            keuzePrijs: function (keuze) {
                var prijs = parseFloat(keuze.price_adjustment) || 0;
                return prijs ? (prijs > 0 ? '+' : '') + window.BoBedrag.bedrag(prijs) : '';
            },

            /** Naam en meerprijs als één tekst (voor plekken zonder eigen kolom). */
            keuzeLabel: function (keuze) {
                var prijs = this.keuzePrijs(keuze);
                return this.keuzeNaam(keuze) + (prijs ? ' ' + prijs : '');
            },

            nieuweLijst: function () {
                var self = this;
                this.melding = '';
                verzoek('POST', '/api/keuzelijsten/', { naam: gettext('Nieuwe keuzelijst') })
                    .then(function (lijst) {
                        self.lijsten.push(lijst);
                        self.startNaam(lijst);
                    })
                    .catch(this._fout.bind(this));
            },

            startNaam: function (lijst) {
                this.bewerkId = lijst.id;
                this.bewerkWaarde = lijst.naam;
                this.$nextTick(function () {
                    var el = document.getElementById('kl-naam-' + lijst.id);
                    if (el) { el.focus(); el.select(); }
                });
            },

            bewaarNaam: function (lijst) {
                var naam = (this.bewerkWaarde || '').trim();
                this.bewerkId = null;
                if (!naam || naam === lijst.naam) return;
                var self = this;
                verzoek('PATCH', '/api/keuzelijsten/' + lijst.id + '/', { naam: naam })
                    .then(function (d) { lijst.naam = d.naam; self.melding = ''; })
                    .catch(this._fout.bind(this));
            },

            verwijderLijst: function (lijst) {
                if (lijst.producten.length) return;
                var self = this;
                verzoek('DELETE', '/api/keuzelijsten/' + lijst.id + '/')
                    .then(function () {
                        self.lijsten = self.lijsten.filter(function (l) { return l.id !== lijst.id; });
                    })
                    .catch(this._fout.bind(this));
            },

            nieuweKeuze: function (lijst, invoer) {
                var naam = (invoer.value || '').trim();
                if (!naam) return;
                var self = this;
                verzoek('POST', '/api/keuzelijsten/' + lijst.id + '/keuzes/', {
                    name: naam,
                    display_order: lijst.keuzes.length
                })
                    .then(function (keuze) { lijst.keuzes.push(keuze); invoer.value = ''; self.melding = ''; })
                    .catch(this._fout.bind(this));
            },

            openKeuze: function (lijst, keuze) {
                this._lijstVanKeuze = lijst;
                this.keuze = Object.assign({}, keuze, {
                    price_adjustment: String(keuze.price_adjustment || '0').replace('.', ',')
                });
            },

            bewaarKeuze: function () {
                var k = this.keuze;
                var lijst = this._lijstVanKeuze;
                var self = this;
                var getal = k.getal === '' || k.getal === null ? null : parseInt(k.getal, 10);
                verzoek('PATCH', '/api/keuzelijsten/' + lijst.id + '/keuzes/' + k.id + '/', {
                    name: k.name,
                    price_adjustment: String(k.price_adjustment || '0').replace(',', '.'),
                    getal: getal,
                    kleur: k.kleur || '',
                    is_active: !!k.is_active
                })
                    .then(function (d) {
                        lijst.keuzes = lijst.keuzes.map(function (x) { return x.id === d.id ? d : x; });
                        self.keuze = null;
                        self.melding = '';
                    })
                    .catch(this._fout.bind(this));
            },

            verwijderKeuze: function () {
                var k = this.keuze;
                var lijst = this._lijstVanKeuze;
                var self = this;
                verzoek('DELETE', '/api/keuzelijsten/' + lijst.id + '/keuzes/' + k.id + '/')
                    .then(function () {
                        lijst.keuzes = lijst.keuzes.filter(function (x) { return x.id !== k.id; });
                        self.keuze = null;
                    })
                    .catch(this._fout.bind(this));
            }
        };
    };
})();
