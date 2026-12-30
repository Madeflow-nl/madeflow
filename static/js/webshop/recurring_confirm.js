/**
 * Bevestigingen op de kaart in Mijn herhalingen (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING).
 *
 * Sla over, Pauzeer en Stoppen tonen eerst een bevestiging met de bestelling(en) die ze
 * raken. Sla over opent eerst een bevestiging met de bestelling die het raakt (preview van de
 * server), en pas de knop "Sla {dag datum} over" voert het uit. De server beslist bij de
 * klik opnieuw; de preview is uitleg, geen afspraak. Laadt ná `recurring.js` en breidt
 * `window.recurringList` uit, zodat pagina's zonder deze bevestigingen (backoffice)
 * `recurring.js` los kunnen blijven laden.
 *
 * Safari 14 baseline: fetch + Promise.then, geen optional chaining, geen window.alert.
 */

// Teksten in de paginataal (61T011) via de statische catalogus; zonder catalogus blijft alles
// woordelijk NL. `zin` vult `%(naam)s` via een vervangfunctie, zodat "$&" letterlijk blijft.
var _bev = {
  gettext: function (s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  },
  ngettext: function (een, meer, n) {
    if (window.django && typeof django.ngettext === 'function') return django.ngettext(een, meer, n);
    return n === 1 ? een : meer;
  },
  zin: function (fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
  },
};

function _hoofdletter(tekst) {
  return tekst ? tekst.charAt(0).toUpperCase() + tekst.slice(1) : '';
}

window.recurringConfirmMixin = function () {
  return {
    skipModal: { open: false, scheduleId: null, data: null, laden: false, bezig: false, error: '' },

    openSkip: function (scheduleId) {
      var self = this;
      self.skipModal = {
        open: true, scheduleId: scheduleId, data: null, laden: true, bezig: false, error: '',
      };
      window.recurringApiCall('GET', '/api/order-schedules/' + scheduleId + '/skip-preview/', null)
        .then(function (response) {
          if (!response.ok) {
            return window.recurringFormatError(response).then(function (msg) {
              self.skipModal.laden = false;
              self.skipModal.error = msg;
            });
          }
          return response.json().then(function (data) {
            self.skipModal.data = data;
            self.skipModal.laden = false;
          });
        })
        .catch(function () {
          self.skipModal.laden = false;
          self.skipModal.error = _bev.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    closeSkip: function () {
      this.skipModal.open = false;
    },

    confirmSkip: function () {
      var self = this;
      if (self.skipModal.bezig) return;
      self.skipModal.bezig = true;
      self.skipModal.error = '';
      // Stuur mee wat de bevestiging liet zien; is dat intussen anders, dan doet de
      // server niets (409) en staat de uitleg hieronder.
      var d = self.skipModal.data;
      window.recurringApiCall(
        'POST',
        '/api/order-schedules/' + self.skipModal.scheduleId + '/skip-next-run/',
        d ? { datum: d.datum } : null
      )
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return window.recurringFormatError(response).then(function (msg) {
            self.skipModal.bezig = false;
            self.skipModal.error = msg;
          });
        })
        .catch(function () {
          self.skipModal.bezig = false;
          self.skipModal.error = _bev.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    // Sla over (61T013): `datum_tekst` komt al in de taal van de klant van de server.
    skipTitel: function () {
      var d = this.skipModal.data;
      if (!d) return '';
      if (d.soort === 'klaarstaand') return _bev.gettext('Deze levering overslaan?');
      if (d.soort === 'vast' && d.vast_betaald) return _bev.gettext('Deze levering is al betaald');
      if (d.soort === 'vast') return _bev.gettext('Deze levering ligt al vast');
      // Hoofdletter op de zin, niet op de dag: in het Frans staat de dag midden in de zin.
      return _hoofdletter(_bev.zin(_bev.gettext('%(dag)s overslaan?'), { dag: d.datum_tekst }));
    },

    skipKnop: function () {
      var d = this.skipModal.data;
      return d ? _bev.zin(_bev.gettext('Sla %(dag)s over'), { dag: d.datum_tekst }) : '';
    },

    skipTerug: function () {
      var d = this.skipModal.data;
      return d && d.soort === 'vast' ? _bev.gettext('Terug') : _bev.gettext('Niet overslaan');
    },

    // Pauzeer: tekst bij de uitgebreide pauze-preview (data komt uit recurring.js).
    pauzeKnop: function () {
      var d = this.pauseModal.data;
      return d && d.tot_tekst
        ? _bev.zin(_bev.gettext('Pauzeer tot en met %(datum)s'), { datum: d.tot_tekst })
        : _bev.gettext('Pauzeer');
    },

    // `ook_niet`: dagen in de taal van de klant van de server (61T011).
    pauzeOokNiet: function () {
      var d = this.pauseModal.data;
      if (!d || !d.ook_niet || !d.ook_niet.length) return '';
      return _bev.zin(
        _bev.ngettext('Ook %(dagen)s komt niet.', 'Ook %(dagen)s komen niet.', d.ook_niet.length),
        { dagen: d.ook_niet.join(', ') }
      );
    },

    resumeModal: { open: false, scheduleId: null, datum: '', bezig: false, error: '' },

    // Hervat: `detail` = { id, datum } van de knop; de datum is uitleg, de server
    // rekent bij de klik opnieuw (`resume_schedule`).
    openResume: function (detail) {
      this.resumeModal = {
        open: true, scheduleId: detail.id, datum: detail.datum || '', bezig: false, error: '',
      };
    },

    closeResume: function () {
      this.resumeModal.open = false;
    },

    bevestigResume: function () {
      var self = this;
      if (self.resumeModal.bezig) return;
      self.resumeModal.bezig = true;
      self.resumeModal.error = '';
      window.recurringApiCall('POST', '/api/order-schedules/' + self.resumeModal.scheduleId + '/resume/', null)
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return window.recurringFormatError(response).then(function (msg) {
            self.resumeModal.bezig = false;
            self.resumeModal.error = msg;
          });
        })
        .catch(function () {
          self.resumeModal.bezig = false;
          self.resumeModal.error = _bev.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    stopModal: { open: false, scheduleId: null, intrekken: false, data: null, laden: false, bezig: false, error: '' },

    // `intrekken`: een vaste bestelling die nog op bevestiging wacht. Zelfde stop,
    // andere woorden (de klant trekt een aanvraag in, er loopt nog niets).
    openStop: function (scheduleId, intrekken) {
      var self = this;
      self.stopModal = {
        open: true, scheduleId: scheduleId, intrekken: !!intrekken, data: null, laden: true,
        bezig: false, error: '',
      };
      window.recurringApiCall('GET', '/api/order-schedules/' + scheduleId + '/stop-preview/', null)
        .then(function (response) {
          if (!response.ok) {
            return window.recurringFormatError(response).then(function (msg) {
              self.stopModal.laden = false;
              self.stopModal.error = msg;
            });
          }
          return response.json().then(function (data) {
            self.stopModal.data = data;
            self.stopModal.laden = false;
          });
        })
        .catch(function () {
          self.stopModal.laden = false;
          self.stopModal.error = _bev.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    closeStop: function () {
      this.stopModal.open = false;
    },

    bevestigStop: function () {
      var self = this;
      if (self.stopModal.bezig) return;
      self.stopModal.bezig = true;
      self.stopModal.error = '';
      var d = self.stopModal.data;
      var vervalt = d ? d.vervalt.map(function (k) { return k.order_number; }) : null;
      window.recurringApiCall(
        'POST',
        '/api/order-schedules/' + self.stopModal.scheduleId + '/stop/',
        vervalt ? { vervalt: vervalt } : null
      )
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return window.recurringFormatError(response).then(function (msg) {
            self.stopModal.bezig = false;
            self.stopModal.error = msg;
          });
        })
        .catch(function () {
          self.stopModal.bezig = false;
          self.stopModal.error = _bev.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    stopDaarna: function () {
      var d = this.stopModal.data;
      if (!d) return '';
      if (this.stopModal.intrekken) return _bev.gettext('Je vaste bestelling start dan niet.');
      // Hele zinnen in de paginataal (61T015); `laatste_tekst` komt al in die taal van de server.
      return d.laatste_tekst
        ? _bev.zin(_bev.gettext('Na %(dag)s komen er geen bestellingen meer.'), { dag: d.laatste_tekst })
        : _bev.gettext('Daarna komen er geen bestellingen meer. Je kunt altijd een nieuwe vaste bestelling beginnen.');
    },
  };
};

// Meng de bevestigingen in `recurringList()` van recurring.js (dat eerder laadt).
(function () {
  var basis = window.recurringList;
  if (!basis) return;
  window.recurringList = function () {
    return Object.assign(basis(), window.recurringConfirmMixin());
  };
})();
