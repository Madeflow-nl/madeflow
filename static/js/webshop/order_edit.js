/**
 * Alpine-component voor de shop edit-pagina (COMMIT_15).
 *
 * `orderEdit(orderId, currentPickupDate, locationId)` -
 * Datum-picker met CalendarUtils + POST naar /api/orders/edit/{id}/pickup-date/.
 *
 * Toekomst (COMMIT_16-17): zelfde component krijgt extra actions voor
 * regels-update en locatie-update.
 *
 * Safari 14 baseline: fetch + Promise.then, geen `crypto.randomUUID()`,
 * `Array.at()`, `structuredClone()`, `Object.hasOwn()`.
 */

// Meldingen in de paginataal (51T011) via de statische catalogus; zonder catalogus blijft
// alles woordelijk NL. Waarden gaan via een vervangfunctie, zodat "$&" letterlijk blijft.
var _oeDjango = window.django || {};
var gettext = typeof _oeDjango.gettext === 'function' ? _oeDjango.gettext : function (s) { return s; };
function _oeZin(fmt, waarden) {
  return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
}

function _oeGetCsrfToken() {
  var el = document.querySelector('[name=csrfmiddlewaretoken]');
  if (el && el.value) return el.value;
  var match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? match[1] : '';
}

function _oeApiCall(method, url, body) {
  var headers = {
    'Content-Type': 'application/json',
    'X-CSRFToken': _oeGetCsrfToken(),
    'X-Requested-With': 'XMLHttpRequest',
  };
  var opts = { method: method, headers: headers, credentials: 'same-origin' };
  if (body !== undefined && body !== null) {
    opts.body = JSON.stringify(body);
  }
  return fetch(url, opts);
}

function _oeFormatError(response) {
  return response.text().then(function (text) {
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
      return _oeZin(gettext('Onbekende fout (status %(status)s).'), { status: response.status });
    } catch (e) {
      return _oeZin(gettext('Server-fout (status %(status)s).'), { status: response.status });
    }
  });
}

// Zoals Object.assign, maar getters blijven getters. Object.assign roept een getter
// één keer aan en kopieert de waarde, waardoor linesTotal, linesDirty, calendarTitle
// en calendarDays op hun beginstand bleven staan (sinds 04e6f3c51, koude blik 30 sep).
function _metGetters(doel, bron) {
  Object.defineProperties(doel, Object.getOwnPropertyDescriptors(bron));
  return doel;
}

window.orderEdit = function (orderId, currentPickupDate, locationId, initialLines, paymentMethod, perPost) {
  // Shared add-product modal state + methods (catalog/categories/showAddModal/
  // addProductToLines/qtyInLines/loadCatalog/openAddModal/closeAddModal) komen
  // uit window.addProductMixin() in _add_product_mixin.js.
  return _metGetters(window.addProductMixin(), {
    orderId: orderId,
    // Postbestelling: de kiezer toont geen vers brood (_add_product_mixin.js).
    catalogDeur: perPost ? 'post' : 'ophalen',
    // Nieuwe producten krijgen de prijs die de server voor deze bestelling rekent.
    catalogBestelling: orderId,
    currentPickupDate: currentPickupDate,
    selectedDate: currentPickupDate,
    locationId: locationId,
    currentLocationId: locationId,
    selectedLocationId: locationId,
    showLocPicker: false,
    locSaving: false,
    locError: '',
    paymentMethod: paymentMethod || '',
    sendConfirmationMail: true,
    availableDates: [],
    closedDates: [],
    calendarMonth: 0,
    calendarYear: 0,
    showPicker: false,
    saving: false,
    error: '',
    toast: '',
    // COMMIT_16: regel-edit state (mixin gebruikt this.lines impliciet)
    lines: (initialLines || []).slice(),  // [{product_id, name, quantity, unit_price_eur}]
    linesSaving: false,
    linesError: '',
    cashDue: '',

    init: function () {
      var initial = new Date(currentPickupDate + 'T00:00:00');
      this.calendarMonth = initial.getMonth();
      this.calendarYear = initial.getFullYear();
      this.fetchAvailableDates();
      this.initialLinesSnap = (initialLines || []).map(function (l) { return [l.product_id, l.quantity]; });
      // Cash-due banner: persistent via URL-param ?cash_due=X.XX
      var params = new URLSearchParams(window.location.search);
      var cd = params.get('cash_due');
      if (cd) this.cashDue = cd;
      // Lazy load catalog meteen bij init (catalog-strip is direct zichtbaar)
      this.loadCatalog();
    },

    // Afhaal- of bezorgdatum voluit in de paginataal (51T009); NL blijft 'nl-NL' zoals voorheen.
    datumTekst: function (dateStr) {
      var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
      var locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
      var opties = { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' };
      return new Date(dateStr + 'T00:00:00').toLocaleDateString(locale, opties);
    },

    dismissCashDue: function () {
      this.cashDue = '';
      var url = new URL(window.location.href);
      url.searchParams.delete('cash_due');
      window.history.replaceState({}, '', url.toString());
    },

    fetchAvailableDates: function () {
      var self = this;
      var params = new URLSearchParams();
      params.set('with_closed', '1');
      if (this.locationId) params.set('location', String(this.locationId));
      fetch('/api/available-dates/?' + params.toString(), {
        credentials: 'same-origin',
      })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          self.availableDates = (data && data.available_dates) || [];
          self.closedDates = (data && data.closed_dates) || [];
        })
        .catch(function () {
          self.availableDates = [];
          self.closedDates = [];
        });
    },

    get calendarTitle() {
      return window.CalendarUtils.calendarTitle(this.calendarMonth, this.calendarYear);
    },

    get calendarDays() {
      return window.CalendarUtils.buildCalendarMonth(
        this.calendarYear,
        this.calendarMonth,
        this.availableDates,
        this.selectedDate,
        this.closedDates
      );
    },

    prevMonth: function () {
      if (this.calendarMonth === 0) {
        this.calendarMonth = 11;
        this.calendarYear--;
      } else {
        this.calendarMonth--;
      }
    },

    nextMonth: function () {
      if (this.calendarMonth === 11) {
        this.calendarMonth = 0;
        this.calendarYear++;
      } else {
        this.calendarMonth++;
      }
    },

    selectDate: function (dateStr) {
      this.selectedDate = dateStr;
      this.error = '';
    },

    openPicker: function () {
      this.showPicker = true;
      this.error = '';
    },

    closePicker: function () {
      this.showPicker = false;
      this.selectedDate = this.currentPickupDate;
      this.error = '';
    },

    // ---- COMMIT_17: locatie-edit ----

    openLocPicker: function () {
      this.showLocPicker = true;
      this.locError = '';
      this.selectedLocationId = this.currentLocationId;
    },

    closeLocPicker: function () {
      this.showLocPicker = false;
      this.selectedLocationId = this.currentLocationId;
      this.locError = '';
    },

    saveLocation: function () {
      if (this.locSaving) return;
      if (parseInt(this.selectedLocationId, 10) === parseInt(this.currentLocationId, 10)) {
        this.closeLocPicker();
        return;
      }
      this.locSaving = true;
      this.locError = '';
      var self = this;
      _oeApiCall('POST', '/api/orders/edit/' + this.orderId + '/location/', {
        pickup_location_id: parseInt(this.selectedLocationId, 10),
        send_confirmation_mail: this.sendConfirmationMail,
      })
        .then(function (r) {
          if (!r.ok) {
            return _oeFormatError(r).then(function (msg) { throw new Error(msg); });
          }
          return r.json();
        })
        .then(function () {
          self.toast = gettext('Locatie gewijzigd');
          setTimeout(function () { window.location.reload(); }, 600);
        })
        .catch(function (err) { self.locError = err.message || gettext('Opslaan mislukt.'); })
        .finally(function () { self.locSaving = false; });
    },

    // ---- COMMIT_16: regel-edit ----

    get linesTotal() {
      var t = 0;
      for (var i = 0; i < this.lines.length; i++) {
        t += parseFloat(this.lines[i].unit_price_eur) * this.lines[i].quantity;
      }
      return t.toFixed(2);
    },

    get linesDirty() {
      // Vergelijk huidige lines met initial-snapshot (via JSON-string)
      return JSON.stringify(this.lines.map(function (l) { return [l.product_id, l.quantity]; }))
        !== JSON.stringify(this.initialLinesSnap);
    },

    initLines: function (initial) {
      this.lines = (initial || []).slice();
      this.initialLinesSnap = (initial || []).map(function (l) { return [l.product_id, l.quantity]; });
    },

    incQty: function (idx) {
      this.lines[idx].quantity++;
    },

    decQty: function (idx) {
      if (this.lines[idx].quantity > 1) this.lines[idx].quantity--;
    },

    removeLine: function (idx) {
      this.lines.splice(idx, 1);
    },

    // loadCatalog / availableCatalog / qtyInLines / addProductToLines komen uit
    // window.addProductMixin() (shared, _add_product_mixin.js).

    saveLines: function () {
      if (this.linesSaving) return;
      this.linesSaving = true;
      this.linesError = '';
      var self = this;
      var payload = {
        lines: this.lines.map(function (l) {
          return { product_id: l.product_id, quantity: l.quantity };
        }),
        send_confirmation_mail: this.sendConfirmationMail,
      };
      _oeApiCall('POST', '/api/orders/edit/' + this.orderId + '/lines/', payload)
        .then(function (r) {
          if (!r.ok) {
            return _oeFormatError(r).then(function (msg) { throw new Error(msg); });
          }
          return r.json();
        })
        .then(function (data) {
          if (data.redirect_url) {
            // Mollie-pad: redirect naar checkout
            window.location.href = data.redirect_url;
            return;
          }
          if (data.cash_due) {
            // Persistent: reload met query-param zodat banner blijft staan
            var u = new URL(window.location.href);
            u.searchParams.set('cash_due', data.cash_due);
            window.location.href = u.toString();
          } else {
            self.toast = gettext('Wijzigingen opgeslagen');
            setTimeout(function () { window.location.reload(); }, 600);
          }
        })
        .catch(function (err) {
          self.linesError = err.message || gettext('Opslaan mislukt.');
        })
        .finally(function () {
          self.linesSaving = false;
        });
    },

    save: function () {
      if (this.saving) return;
      if (this.selectedDate === this.currentPickupDate) {
        this.closePicker();
        return;
      }
      this.saving = true;
      this.error = '';
      var self = this;
      var url = '/api/orders/edit/' + this.orderId + '/pickup-date/';
      _oeApiCall('POST', url, { pickup_date: this.selectedDate })
        .then(function (r) {
          if (!r.ok) {
            return _oeFormatError(r).then(function (msg) {
              throw new Error(msg);
            });
          }
          return r.json();
        })
        .then(function (data) {
          self.currentPickupDate = data.pickup_date;
          self.toast = gettext('Datum gewijzigd');
          self.showPicker = false;
          setTimeout(function () { self.toast = ''; window.location.reload(); }, 800);
        })
        .catch(function (err) {
          self.error = err.message || gettext('Wijzigen mislukt.');
        })
        .finally(function () {
          self.saving = false;
        });
    },
  });
};
