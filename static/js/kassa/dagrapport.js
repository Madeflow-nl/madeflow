/**
 * Orders › Dagrapport in de kassa (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT).
 * Haalt /api/dagrapport/?dag=JJJJ-MM-DD op bij het tonen van de tab en bij de pijltjes.
 * Een kassadag loopt van 06:00 tot 06:00 (de server bepaalt welke dag "vandaag" is).
 */
(function () {
    'use strict';

    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function isoPlus(iso, dagen) {
        var d = new Date(iso + 'T12:00:00');
        d.setDate(d.getDate() + dagen);
        return d.toISOString().slice(0, 10);
    }

    window.kassaDagrapport = function () {
        return {
            dag: '',
            data: null,
            fout: false,

            /** Staat de tab al open bij het laden (bijv. via /#dagrapport), dan meteen ophalen. */
            init: function () {
                var paneel = this.$el.closest('.k-panel');
                if (paneel && paneel.classList.contains('is-active')) this.laad();
            },

            laad: function () {
                var self = this;
                var url = '/api/dagrapport/' + (this.dag ? '?dag=' + this.dag : '');
                fetch(url, { credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) {
                        self.fout = !d;
                        if (d) { self.data = d; self.dag = d.dag; }
                    })
                    .catch(function () { self.fout = true; });
            },

            schuif: function (dagen) {
                if (!this.dag) return;
                this.dag = isoPlus(this.dag, dagen);
                this.laad();
            },

            eur: function (bedrag) {
                var taal = document.documentElement.lang || 'nl';
                return new Intl.NumberFormat(taal, { style: 'currency', currency: 'EUR' })
                    .format(parseFloat(bedrag || 0));
            },

            kopTekst: function () {
                if (!this.dag) return '';
                var taal = document.documentElement.lang || 'nl';
                var d = new Date(this.dag + 'T12:00:00');
                var morgen = new Date(this.dag + 'T12:00:00');
                morgen.setDate(morgen.getDate() + 1);
                var f = function (x) {
                    return x.toLocaleDateString(taal, { weekday: 'short', day: 'numeric', month: 'short' });
                };
                return gettext('Kassadag') + ' ' + f(d) + ' 06:00 – ' + f(morgen) + ' 06:00';
            }
        };
    };
})();
