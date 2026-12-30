// @ts-nocheck
/* helpers mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { datumLang } from './taal.js';

var HelpersMixin = {
      _formatDecimal: function (val) {
        if (!val) return '0,00';
        return parseFloat(val).toFixed(2).replace('.', ',');
      },

      _csrfToken: function () {
        var el = document.querySelector('[name=csrfmiddlewaretoken]');
        if (el) return el.value;
        var match = document.cookie.match(/csrftoken=([^;]+)/);
        return match ? match[1] : '';
      },

      // is_new_until = vandaag + 30 dagen als 'YYYY-MM-DD'. Enige bron voor de
      // +30-berekening (gebruikt door save() en de newUntilLabel-hint).
      _computeNewUntilIso: function () {
        var d = new Date();
        d.setDate(d.getDate() + 30);
        return d.toISOString().slice(0, 10);
      },

      // 'YYYY-MM-DD' -> NL-datum, bv. "7 juli 2026". Datum uit componenten
      // gebouwd zodat een tijdzone-offset de dag niet verschuift.
      _formatDutchDate: function (iso) {
        if (!iso) return '';
        var parts = iso.split('-');
        var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
        return datumLang(d);
      },

      // Voorraad-cijfers overnemen uit een server-respons. Altijd server-truth:
      // de stand wordt nooit client-side bijgewerkt, want de claims (ook die van
      // andere kanalen) kent alleen de server.
      _setVoorraad: function (data) {
        if (data.voorraad_totaal == null) {
          this.voorraadTotaal = null;
          this.voorraadBeschikbaar = null;
          return;
        }
        this.voorraadTotaal = data.voorraad_totaal;
        this.voorraadBeschikbaar = data.voorraad_beschikbaar;
        this.voorraadStand = data.voorraad_totaal;
      }
};

export { HelpersMixin };
