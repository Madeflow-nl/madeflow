/**
 * Retour aanmelden op de statuspagina (docs/features/retour.md, Aanmelden).
 *
 * Geneste Alpine-component onder de statuspagina; leest `order.retour` uit de
 * status-API (alleen regels die nog terug kunnen) en post naar
 * /api/orders/<token>/retour/. De server toetst alles opnieuw; de browser rekent niets.
 * Safari 14 / iOS 14: geen optional chaining, geen nieuwe Web API zonder fallback.
 */
window.retourFormulier = function (token) {
  'use strict';

  // Meldingen via de JS-catalogus van de pagina (75T004); zonder catalogus NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  var GEEN_VERBINDING = gettext('Geen verbinding. Probeer het zo nog eens.');

  return {
    open: false,
    gekozen: {},
    aantallen: {},
    reden: '',
    retourcode: '',
    bezig: false,
    fout: '',
    gelukt: false,

    init: function () {
      // Een gratis-retourlink (COMMIT_29) opent het formulier met de code al ingevuld. De code
      // staat in het fragment (#retourcode=...), nooit in de querystring, en verdwijnt daarna
      // uit de adresbalk.
      var match = /[#&]retourcode=([^&]+)/.exec(window.location.hash || '');
      if (match) {
        this.retourcode = decodeURIComponent(match[1]);
        this.open = true;
        if (window.history && window.history.replaceState) {
          window.history.replaceState(null, '', window.location.pathname + window.location.search);
        }
      }
    },

    kies: function (regel) {
      var id = regel.orderregel_id;
      this.gekozen[id] = !this.gekozen[id];
      if (!this.aantallen[id]) this.aantallen[id] = regel.max;
    },

    aantalOpties: function (regel) {
      var opties = [];
      for (var i = 1; i <= regel.max; i++) opties.push(i);
      return opties;
    },

    gekozenRegels: function () {
      var uit = [];
      var self = this;
      Object.keys(this.gekozen).forEach(function (id) {
        if (self.gekozen[id]) uit.push({ orderregel_id: Number(id), aantal: Number(self.aantallen[id]) || 1 });
      });
      return uit;
    },

    get kanVersturen() {
      // De reden is optioneel: binnen de bedenktijd hoeft de klant niets uit te leggen.
      return !this.bezig && this.gekozenRegels().length > 0;
    },

    /** Haal de betaallink van de server en ga erheen; het bedrag rekent de server. */
    betaal: function (retourId) {
      this.bezig = true;
      this.fout = '';
      var self = this;
      fetch('/api/orders/' + encodeURIComponent(token) + '/retour/' + Number(retourId) + '/betalen/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      }).then(function (res) {
        return res.json().then(function (data) { return { ok: res.ok, data: data }; }, function () {
          return { ok: false, data: {} };
        });
      }).then(function (antwoord) {
        if (antwoord.ok && antwoord.data.betaal_url) {
          window.location.href = antwoord.data.betaal_url;
          return;
        }
        self.bezig = false;
        self.fout = antwoord.data.error || gettext('Betalen lukt nu niet. Probeer het later nog eens.');
      }).catch(function () {
        self.bezig = false;
        self.fout = GEEN_VERBINDING;
      });
    },

    verstuur: function () {
      if (!this.kanVersturen) return;
      this.bezig = true;
      this.fout = '';
      var self = this;
      fetch('/api/orders/' + encodeURIComponent(token) + '/retour/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ regels: this.gekozenRegels(), reden: this.reden, code: this.retourcode })
      }).then(function (res) {
        return res.json().then(function (data) { return { ok: res.ok, data: data }; }, function () {
          return { ok: false, data: {} };
        });
      }).then(function (antwoord) {
        self.bezig = false;
        if (!antwoord.ok) {
          self.fout = antwoord.data.error || gettext('Dat lukte niet. Controleer je keuze en probeer het opnieuw.');
          return;
        }
        self.gelukt = true;
        self.open = false;
        self.gekozen = {};
        if (typeof self.loadOrder === 'function') self.loadOrder();
      }).catch(function () {
        self.bezig = false;
        self.fout = GEEN_VERBINDING;
      });
    }
  };
};
