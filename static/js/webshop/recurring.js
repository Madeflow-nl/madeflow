/**
 * Alpine-componenten voor herhaal-bestellingen flow.
 *
 * Twee componenten:
 * 1. `recurringList()` - voor /account/mijn-herhalingen/ pagina: pauze + stop knoppen
 *    per schedule, opent pause-modal, roept DRF API aan, refresh pagina na succes.
 * 2. `recurringCreate(orderId)` - voor "Herhaal automatisch" knop op bestellingen:
 *    opent create-modal, frequency + start-date input, POST naar /api/order-schedules/.
 *
 * Safari 14 baseline: gebruikt fetch + Promise.then, geen `crypto.randomUUID()`,
 * `Array.at()`, `structuredClone()`, `Object.hasOwn()`. Geen optional chaining op
 * properties die undefined kunnen zijn (gebruikt explicit && guards).
 */

// Teksten in de paginataal (61T001) via de statische catalogus; zonder catalogus (backoffice)
// blijft alles woordelijk NL. `zin` vult `%(naam)s` via een vervangfunctie, zodat "$&" letterlijk blijft.
var _rec = {
  gettext: function (s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  },
  zin: function (fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
  },
};

function _getCsrfToken() {
  var el = document.querySelector('[name=csrfmiddlewaretoken]');
  if (el && el.value) return el.value;
  var match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? match[1] : '';
}

function _apiCall(method, url, body) {
  var headers = {
    'Content-Type': 'application/json',
    'X-CSRFToken': _getCsrfToken(),
    'X-Requested-With': 'XMLHttpRequest',
  };
  var opts = { method: method, headers: headers, credentials: 'same-origin' };
  if (body !== undefined && body !== null) {
    opts.body = JSON.stringify(body);
  }
  return fetch(url, opts);
}

/**
 * Bouw nette error-message uit een non-ok response. Onderscheid tussen
 * 400-met-JSON (validatie-fout: toon veld-message), 4xx/5xx-met-HTML
 * (server-fout: toon status-code), en parse-failure.
 */
function _formatResponseError(response) {
  return response.text().then(function (text) {
    var status = response.status;
    try {
      var data = JSON.parse(text);
      if (data && typeof data === 'object') {
        var keys = Object.keys(data);
        for (var i = 0; i < keys.length; i++) {
          var val = data[keys[i]];
          if (val && val.length) {
            return Array.isArray(val) ? String(val[0]) : String(val);
          }
        }
        if (data.detail) return String(data.detail);
      }
      return _rec.zin(_rec.gettext('Onbekende fout (status %(status)s).'), { status: status });
    } catch (e) {
      return _rec.zin(_rec.gettext('Server-fout (status %(status)s).'), { status: status });
    }
  });
}

// Gedeeld met `recurring_extra.js`: één plek voor CSRF, headers en foutteksten.
window.recurringApiCall = _apiCall;
window.recurringFormatError = _formatResponseError;

window.recurringList = function () {
  return {
    pauseModal: { open: false, scheduleId: null, until: '', error: '', preview: '', data: null },
    // Paneel "Betaalwijze wijzigen": opent vanuit de kolom Betaling in het
    // backoffice-overzicht. Op de klant-pagina bestaat die kolom niet, dus daar
    // blijft dit ongebruikt.
    paymentPanel: { open: false, scheduleId: null, method: '', error: '', message: '' },

    openPaymentPanel: function (scheduleId, huidige) {
      this.paymentPanel.scheduleId = scheduleId;
      this.paymentPanel.method = huidige || 'on_account';
      this.paymentPanel.error = '';
      this.paymentPanel.message = '';
      this.paymentPanel.open = true;
    },

    closePaymentPanel: function () {
      this.paymentPanel.open = false;
    },

    submitPaymentMethod: function () {
      var self = this;
      var scheduleId = this.paymentPanel.scheduleId;
      _apiCall(
        'POST',
        '/api/order-schedules/' + scheduleId + '/template-payment-method/',
        { payment_method: this.paymentPanel.method }
      )
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return _formatResponseError(response).then(function (msg) {
            self.paymentPanel.error = msg;
          });
        })
        .catch(function () {
          self.paymentPanel.error = _rec.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    resendInvite: function (scheduleId) {
      var self = this;
      self.paymentPanel.message = '';
      self.paymentPanel.error = '';
      _apiCall('POST', '/api/order-schedules/' + scheduleId + '/mandate-invite/', {})
        .then(function (response) {
          return response.json().then(function (data) {
            if (response.ok) {
              self.paymentPanel.message = (data && data.message) || _rec.gettext('De mail is verstuurd.');
              return;
            }
            self.paymentPanel.error =
              (data && (data.message || (data.non_field_errors || [])[0])) ||
              _rec.gettext('Versturen lukte niet.');
          });
        })
        .catch(function () {
          self.paymentPanel.error = _rec.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    openPause: function (scheduleId) {
      this.pauseModal.scheduleId = scheduleId;
      var tomorrow = new Date();
      tomorrow.setDate(tomorrow.getDate() + 7);
      this.pauseModal.until = tomorrow.toISOString().slice(0, 10);
      this.pauseModal.error = '';
      this.pauseModal.preview = '';
      this.pauseModal.data = null;
      this.pauseModal.open = true;
      this.previewPause();
    },

    closePause: function () {
      this.pauseModal.open = false;
    },

    previewPause: function () {
      // Toont de uitkomst (eerste afhaal na de pauze) vóór bevestigen. Rekent
      // server-side via first_run_after (single-source). Stil falen: de preview
      // is optioneel, de echte pauze rekent 'm sowieso opnieuw.
      var self = this;
      self.pauseModal.preview = '';
      self.pauseModal.data = null;
      var scheduleId = this.pauseModal.scheduleId;
      var until = this.pauseModal.until;
      if (!scheduleId || !until) return;
      var url =
        '/api/order-schedules/' +
        scheduleId +
        '/pause-preview/?until_date=' +
        encodeURIComponent(until);
      _apiCall('GET', url, null)
        .then(function (response) {
          if (!response.ok) return;
          return response.json().then(function (data) {
            self.pauseModal.preview = (data && data.resume_date_display) || '';
            // Klantkaart: orderkaarten van wat vervalt of doorgaat (pauze-preview).
            self.pauseModal.data = data || null;
          });
        })
        .catch(function () {
          /* preview is optioneel; stil laten */
        });
    },

    submitPause: function () {
      var self = this;
      var scheduleId = this.pauseModal.scheduleId;
      var until = this.pauseModal.until;
      if (!until) {
        self.pauseModal.error = _rec.gettext('Kies een datum.');
        return;
      }
      var body = { until_date: until };
      // Klantkaart: stuur mee wat de bevestiging als "vervalt" liet zien (409 als dat
      // intussen anders is). De backoffice heeft geen pauze-preview-data.
      if (self.pauseModal.data && self.pauseModal.data.vervalt) {
        body.vervalt = self.pauseModal.data.vervalt.map(function (k) { return k.order_number; });
      }
      _apiCall('POST', '/api/order-schedules/' + scheduleId + '/pause/', body)
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return _formatResponseError(response).then(function (msg) {
            self.pauseModal.error = msg;
          });
        })
        .catch(function () {
          self.pauseModal.error = _rec.gettext('Geen verbinding met server. Check je internet.');
        });
    },

    setPauseUntilNextMonth: function () {
      // Shortcut: zet pauseModal.until naar de 1e van de volgende maand
      var now = new Date();
      var nextMonth = new Date(now.getFullYear(), now.getMonth() + 1, 1);
      this.pauseModal.until = nextMonth.toISOString().slice(0, 10);
    },

    // Backoffice (overzicht, paneel, klantkaart). Mijn herhalingen gebruikt de
    // stop-bevestigingsmodal (`openStop` in recurring_confirm.js).
    confirmStop: function (scheduleId) {
      if (!window.confirm(_rec.gettext('Weet je zeker dat je deze herhaling wilt stoppen?'))) return;
      _apiCall('POST', '/api/order-schedules/' + scheduleId + '/stop/', null)
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return _formatResponseError(response).then(function (msg) {
            window.alert(_rec.zin(_rec.gettext('Stoppen mislukt: %(fout)s'), { fout: msg }));
          });
        })
        .catch(function () {
          window.alert(_rec.gettext('Geen verbinding met server. Check je internet.'));
        });
    },

    confirmResume: function (scheduleId) {
      _apiCall('POST', '/api/order-schedules/' + scheduleId + '/resume/', null)
        .then(function (response) {
          if (response.ok) {
            window.location.reload();
            return;
          }
          return _formatResponseError(response).then(function (msg) {
            window.alert(_rec.zin(_rec.gettext('Hervatten mislukt: %(fout)s'), { fout: msg }));
          });
        })
        .catch(function () {
          window.alert(_rec.gettext('Geen verbinding met server. Check je internet.'));
        });
    },
  };
};

/**
 * "zaterdag 6 september 2026" uit een ISO-datum, of leeg als er niets staat.
 *
 * Handmatig gesplitst en niet via `new Date('2026-09-06')`: die parse is UTC en
 * schuift in een westelijke tijdzone een dag terug. Safari 14 kent
 * `toLocaleDateString` met opties gewoon.
 */
function _datumNl(isoDatum) {
  if (!isoDatum) return '';
  var delen = isoDatum.split('-');
  if (delen.length !== 3) return '';
  var d = new Date(Number(delen[0]), Number(delen[1]) - 1, Number(delen[2]));
  if (isNaN(d.getTime())) return '';
  // Paginataal (61T001); NL blijft 'nl-NL' zoals voorheen.
  var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
  var locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
  return d.toLocaleDateString(locale, {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  });
}

window.recurringCreate = function (orderId, customerId, redirectUrl, startVoorstel) {
  return {
    redirectUrl: redirectUrl || '/account/bestellingen/',
    // De eerste dag die echt kan (server: afhaalpunt open, producten te krijgen); leeg = morgen.
    startVoorstel: startVoorstel || '',
    open: false,
    frequency: 'weekly',
    weekdayMask: [],
    intervalDays: 7,
    startDate: '',
    // Leeg = de betaalwijze van de bron-bestelling houden (bestaand gedrag).
    paymentMethod: '',
    error: '',
    submitting: false,

    /**
     * Regel 2 van het uitleg-blok, in de woorden van wat de klant net koos.
     *
     * De server kan die zin niet vooraf zetten: het ritme en de startdatum
     * staan pas vast als de klant ze in deze modal aanwijst. Een vaste zin
     * tonen zou "elke week" beloven aan iemand die "maandelijks" koos.
     */
    get ritmeZin() {
      var labels = {
        weekly: _rec.gettext('Elke week'),
        biweekly: _rec.gettext('Om de week'),
        monthly: _rec.gettext('Elke maand'),
        specific_weekdays: _rec.gettext('Op de dagen die je hierboven koos'),
        custom_interval: _rec.zin(_rec.gettext('Om de %(aantal)s dagen'), { aantal: this.intervalDays }),
      };
      var label = labels[this.frequency] || labels.weekly;
      var datum = _datumNl(this.startDate);
      return datum
        ? _rec.zin(_rec.gettext('%(ritme)s, voor het eerst op %(datum)s.'), { ritme: label, datum: datum })
        : label + '.';
    },

    openModal: function () {
      var tomorrow = new Date();
      tomorrow.setDate(tomorrow.getDate() + 1);
      this.startDate = this.startVoorstel || tomorrow.toISOString().slice(0, 10);
      this.error = '';
      this.open = true;
    },

    closeModal: function () {
      this.open = false;
    },

    toggleWeekday: function (day) {
      var idx = this.weekdayMask.indexOf(day);
      if (idx === -1) {
        this.weekdayMask.push(day);
      } else {
        this.weekdayMask.splice(idx, 1);
      }
    },

    submit: function () {
      var self = this;
      if (self.submitting) return;
      var payload = {
        customer: customerId,
        template_order: orderId,
        frequency: self.frequency,
        weekday_mask: self.frequency === 'specific_weekdays' ? self.weekdayMask : [],
        interval_days: self.frequency === 'custom_interval' ? self.intervalDays : null,
        start_date: self.startDate,
      };
      if (self.paymentMethod) {
        payload.payment_method = self.paymentMethod;
      }
      self.submitting = true;
      self.error = '';
      _apiCall('POST', '/api/order-schedules/', payload)
        .then(function (response) {
          self.submitting = false;
          if (response.status === 201) {
            window.location.href = self.redirectUrl;
            return;
          }
          return _formatResponseError(response).then(function (msg) {
            self.error = msg;
          });
        })
        .catch(function () {
          self.submitting = false;
          self.error = _rec.gettext('Geen verbinding met server. Check je internet.');
        });
    },
  };
};
