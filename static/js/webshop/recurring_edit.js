/**
 * Alpine-component voor coherente edit-mode van een recurring schedule
 * op /account/mijn-herhalingen/ (COMMIT_20+21).
 *
 * Eén "Wijzig"-knop zet de hele card in edit-mode: datum, locatie en producten
 * worden tegelijk bewerkbaar. Onderaan één "Opslaan"-knop die alleen gewijzigde
 * velden achter elkaar PATCHt naar de juiste endpoints (1-3 calls).
 *
 * `recurringEdit(scheduleId, initialLines, isPaused, config)` waar config =
 * { currentNextRunDate, currentLocationId, locations }.
 *
 * Spread via Object.assign(window.addProductMixin(), {...}) voor de gedeelde
 * "Voeg toe uit assortiment"-modal.
 *
 * Safari 14 baseline: geen optional chaining, geen Array.at(), geen
 * crypto.randomUUID() of structuredClone().
 */

// Teksten in de paginataal (61T009) via de statische catalogus; zonder catalogus blijft alles
// woordelijk NL. `zin` vult `%(naam)s` via een vervangfunctie, zodat "$&" letterlijk blijft.
var _recEdit = {
  gettext: function (s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  },
  pgettext: function (ctx, s) {
    return window.django && typeof django.pgettext === 'function' ? django.pgettext(ctx, s) : s;
  },
  zin: function (fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return String(waarden[k]); });
  },
  // Volle weekdag ("vrijdag") in de paginataal via Intl; NL de vaste namen.
  weekdag: function (dt) {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    if (taal.indexOf('nl') !== 0 && window.Intl) {
      try {
        return dt.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { weekday: 'long' });
      } catch (e) { /* NL-terugval */ }
    }
    return window.CalendarUtils.DAY_NAMES_LONG[dt.getDay()];
  },
  // Datum in een melding na opslaan (61T010): de paginataal via Intl; NL exact
  // `formatDateLabel`, met `klein` midden in de zin in kleine letters ("za 17 oktober").
  dagInZin: function (d, klein) {
    var label = window.CalendarUtils.formatDateLabelTaal(d);
    return klein && label === window.CalendarUtils.formatDateLabel(d) ? label.toLowerCase() : label;
  },
};

function _recGetCsrfToken() {
  var el = document.querySelector('[name=csrfmiddlewaretoken]');
  if (el && el.value) return el.value;
  var match = document.cookie.match(/csrftoken=([^;]+)/);
  return match ? match[1] : '';
}

function _recApiCall(url, body) {
  return fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': _recGetCsrfToken(),
      'X-Requested-With': 'XMLHttpRequest',
    },
    credentials: 'same-origin',
    body: JSON.stringify(body),
  });
}

function _recFormatError(response) {
  return response.text().then(function (text) {
    try {
      var data = JSON.parse(text);
      if (data && data.detail) return String(data.detail);
      if (data && typeof data === 'object') {
        var keys = Object.keys(data);
        for (var i = 0; i < keys.length; i++) {
          var val = data[keys[i]];
          if (val && val.length) {
            return Array.isArray(val) ? String(val[0]) : String(val);
          }
        }
      }
      return _recEdit.zin(_recEdit.gettext('Onbekende fout (status %(status)s).'), { status: response.status });
    } catch (e) {
      return _recEdit.zin(_recEdit.gettext('Server-fout (status %(status)s).'), { status: response.status });
    }
  });
}

window.recurringEdit = function (scheduleId, initialLines, isPaused, config) {
  config = config || {};
  var initLines = (initialLines || []).slice();
  return Object.assign(window.addProductMixin(), {
    scheduleId: scheduleId,
    isPaused: !!isPaused,

    // Mode-toggle: false = view-mode, true = edit-mode (card krijgt accent-border).
    editMode: false,

    // Producten state
    lines: initLines.slice(),
    initialSnap: initLines.map(function (l) { return [l.product_id, l.quantity]; }),

    // Datum state (currentX = baseline van server; selectedX = wat klant heeft gekozen)
    currentNextRunDate: config.currentNextRunDate || '',
    selectedDate: config.currentNextRunDate || '',
    availableDates: [],
    closedDates: [],
    calendarMonth: 0,
    calendarYear: 0,
    showCalendar: false,  // overlay-popover

    // Locatie state
    currentLocationId: config.currentLocationId || null,
    selectedLocationId: config.currentLocationId || null,
    locations: config.locations || [],

    // Frequency state (COMMIT_22)
    currentFrequency: config.currentFrequency || 'weekly',
    selectedFrequency: config.currentFrequency || 'weekly',
    currentWeekdayMask: (config.currentWeekdayMask || []).slice(),
    selectedWeekdayMask: (config.currentWeekdayMask || []).slice(),
    currentIntervalDays: config.currentIntervalDays || null,
    selectedIntervalDays: config.currentIntervalDays || null,

    // Afhalen waarvoor de bestelling al klaarstaat (zie
    // _annoteer_klaarstaande_afhalen). Welke daarvan met een gekozen dag
    // meeverhuist, bepaalt `pendingRunForSelectedDate` op afstand.
    pendingRuns: config.pendingRuns || [],
    // Staat er een bestelling klaar (state B/C), dan zegt de melding boven Opslaan
    // voor welke bestelling een wijziging van producten of locatie geldt.
    leveringMelding: config.leveringMelding || false,
    // Bestelnummer dat de melding noemde; mee naar de server zodat die kan weigeren
    // als de klaarstaande bestelling intussen vastligt (koude blik ronde 3).
    leveringOrder: config.leveringOrder || '',

    // Save state
    saving: false,
    error: '',
    toast: '',

    initEdit: function () {
      if (this.currentNextRunDate) {
        var initial = new Date(this.currentNextRunDate + 'T00:00:00');
        this.calendarMonth = initial.getMonth();
        this.calendarYear = initial.getFullYear();
      }
      // Wanneer klant van locatie wisselt: refetch available-dates voor nieuwe locatie
      // en invalideer de selectedDate als die niet meer past (anders krijgt klant
      // pas bij Opslaan een 400 "locatie gesloten op deze dag").
      // Filter ook de weekday-mask op chips die nog op de nieuwe locatie kunnen.
      var self = this;
      this.$watch('selectedLocationId', function () {
        self.fetchAvailableDates();
        self.selectedWeekdayMask = self.selectedWeekdayMask.filter(function (day) {
          return self.isWeekdayAvailableOnLocation(day);
        });
      });
    },

    // ---- Mode-toggle ----

    enterEditMode: function () {
      this.editMode = true;
      this.error = '';
      this.toast = '';
      this.loadCatalog();
      // preserveCurrent=true: behoud de bestaande afhaaldatum bij openen, zodat
      // een pure artikel-edit geen datum-herkeuze afdwingt (item A).
      this.fetchAvailableDates(true);
    },

    cancelEditMode: function () {
      this.editMode = false;
      this.showCalendar = false;
      // Reset alle pending wijzigingen naar baseline
      this.lines = initLines.slice();
      this.selectedDate = this.currentNextRunDate;
      this.selectedLocationId = this.currentLocationId;
      this.selectedFrequency = this.currentFrequency;
      this.selectedWeekdayMask = this.currentWeekdayMask.slice();
      this.selectedIntervalDays = this.currentIntervalDays;
      this.error = '';
    },

    // ---- COMMIT_22: frequency helpers ----

    toggleWeekday: function (day) {
      if (!this.isWeekdayAvailableOnLocation(day)) return;
      var idx = this.selectedWeekdayMask.indexOf(day);
      if (idx >= 0) this.selectedWeekdayMask.splice(idx, 1);
      else this.selectedWeekdayMask.push(day);
    },

    isWeekdaySelected: function (day) {
      return this.selectedWeekdayMask.indexOf(day) >= 0;
    },

    // Een weekday-chip (Python idx 0=ma..6=zo) is beschikbaar als de huidige
    // selectedLocation open is op die ISO-day (1=ma..7=zo). Lege open_days =
    // altijd open. Wordt gebruikt om chips visueel te disabelen + om mask te
    // filteren bij locatie-switch.
    isWeekdayAvailableOnLocation: function (day) {
      var loc = this._currentLocationObj();
      if (!loc || !loc.open_days || loc.open_days.length === 0) return true;
      return loc.open_days.indexOf(day + 1) !== -1;
    },

    _currentLocationObj: function () {
      var locId = parseInt(this.selectedLocationId, 10);
      for (var i = 0; i < this.locations.length; i++) {
        if (parseInt(this.locations[i].id, 10) === locId) return this.locations[i];
      }
      return null;
    },

    frequencyDirty: function () {
      if (this.selectedFrequency !== this.currentFrequency) return true;
      if (this.selectedFrequency === 'specific_weekdays') {
        return JSON.stringify(this.selectedWeekdayMask.slice().sort())
          !== JSON.stringify(this.currentWeekdayMask.slice().sort());
      }
      if (this.selectedFrequency === 'custom_interval') {
        return parseInt(this.selectedIntervalDays, 10) !== parseInt(this.currentIntervalDays, 10);
      }
      return false;
    },

    // ---- Datum-overlay ----

    toggleCalendar: function () {
      this.showCalendar = !this.showCalendar;
    },

    closeCalendar: function () {
      this.showCalendar = false;
    },

    fetchAvailableDates: function (preserveCurrent) {
      var self = this;
      var params = new URLSearchParams();
      var locId = this.selectedLocationId || this.currentLocationId;
      if (locId) params.set('location', String(locId));
      params.set('with_closed', '1');
      fetch('/api/available-dates/?' + params.toString(), { credentials: 'same-origin' })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          // Een extra open dag is geen dag voor een vaste bestelling: de server weigert
          // hem (recurring_orders/services/extra_open_day.py), dus hier niet aanbieden.
          self.availableDates = ((data && data.available_dates) || []).filter(function (d) {
            return !(d && d.extra_open);
          });
          self.closedDates = (data && data.closed_dates) || [];
          // Bij het OPENEN van bewerken (preserveCurrent) behouden we de al
          // ingestelde afhaaldatum als default, ook als die buiten het huidige
          // boekbare venster valt: de klant hoeft geen nieuwe datum te kiezen om
          // alleen artikelen te wijzigen (de datum wordt dan niet meegestuurd,
          // dus geen 400). Alleen bij een actieve locatie-wijziging invalideren
          // we een keuze die niet meer past.
          if (
            !preserveCurrent &&
            self.selectedDate &&
            self.availableDates.indexOf(self.selectedDate) === -1
          ) {
            self.selectedDate = '';
            self.dateError = _recEdit.gettext('Kies een nieuwe dag: je vorige keuze past niet op deze locatie.');
          } else {
            self.dateError = '';
          }
        })
        .catch(function () { self.availableDates = []; });
    },

    calendarTitle: function () {
      return window.CalendarUtils.calendarTitle(this.calendarMonth, this.calendarYear);
    },

    calendarDays: function () {
      return window.CalendarUtils.buildCalendarMonth(
        this.calendarYear,
        this.calendarMonth,
        this.availableDates,
        this.selectedDate,
        this.closedDates
      );
    },

    prevMonth: function () {
      if (this.calendarMonth === 0) { this.calendarMonth = 11; this.calendarYear--; }
      else { this.calendarMonth--; }
    },

    nextMonth: function () {
      if (this.calendarMonth === 11) { this.calendarMonth = 0; this.calendarYear++; }
      else { this.calendarMonth++; }
    },

    selectDate: function (dateStr) {
      this.selectedDate = dateStr;
      this.showCalendar = false;
    },

    // ---- Datum-label helpers ----

    selectedDateLabel: function () {
      if (!this.selectedDate) return '';
      return window.CalendarUtils.formatDateLabelTaal(this.selectedDate);
    },

    _dagenTussen: function (a, b) {
      var da = new Date(a + 'T00:00:00');
      var db = new Date(b + 'T00:00:00');
      return Math.abs(Math.round((da - db) / 86400000));
    },

    // De bestelling die de klant bedoelt met zijn keuze: de klaarstaande afhaal
    // die er het dichtst bij ligt, en alleen als die dichterbij is dan de
    // eerstvolgende geplande keer. Exact dezelfde afweging als `verhuist_mee`
    // server-side, en zonder ritme-kennis hier, dus scherm en server kunnen niet
    // uit elkaar lopen.
    pendingRunForSelectedDate: function () {
      if (!this.selectedDate || !this.pendingRuns.length) return null;
      var self = this;
      var dichtstbij = null;
      var beste = null;
      this.pendingRuns.forEach(function (run) {
        var afstand = self._dagenTussen(run.run_date, self.selectedDate);
        if (beste === null || afstand < beste) {
          beste = afstand;
          dichtstbij = run;
        }
      });
      if (dichtstbij === null) return null;
      var naarGeplandeKeer = this._dagenTussen(this.currentNextRunDate, this.selectedDate);
      return beste < naarGeplandeKeer ? dichtstbij : null;
    },

    weekdayName: function (dateStr) {
      var parts = dateStr.split('-');
      var dt = new Date(parseInt(parts[0], 10), parseInt(parts[1], 10) - 1, parseInt(parts[2], 10));
      return _recEdit.weekdag(dt);
    },

    // Wat de klant na het opslaan leest. De server is leidend: hij weet of de
    // bestelling echt is meeverhuisd. Tussen het openen van het paneel en het
    // opslaan kan de cutoff verstreken zijn, en dan klopt de belofte uit
    // `dateHint()` niet meer.
    saveToast: function (dateResult) {
      var opgeslagen = _recEdit.gettext('Wijzigingen opgeslagen');
      if (!dateResult) return opgeslagen;
      if (dateResult.moved_order && dateResult.moved_order.pickup_date) {
        return _recEdit.zin(_recEdit.gettext('Opgeslagen. Je bestelling staat nu op %(dag)s.'), {
          dag: _recEdit.dagInZin(dateResult.moved_order.pickup_date),
        });
      }
      if (dateResult.stuck_order && dateResult.stuck_order.pickup_date) {
        return _recEdit.zin(
          _recEdit.gettext('Opgeslagen. Je bestelling van %(dag)s was al in de maak en blijft op die dag.'),
          { dag: _recEdit.dagInZin(dateResult.stuck_order.pickup_date) }
        );
      }
      return opgeslagen;
    },

    // "Je eenmalige aanpassing voor za 17 oktober vervalt, ..." (hele zin, ADR-0010);
    // de opsomming via de gedeelde zin met context "opsomming" (61T004).
    vervallenZin: function (dagen) {
      var labels = dagen.map(function (d) { return _recEdit.dagInZin(d, true); });
      if (labels.length === 1) {
        return _recEdit.zin(
          _recEdit.gettext('Je eenmalige aanpassing voor %(dag)s vervalt, want die dag is geen levering meer.'),
          { dag: labels[0] }
        );
      }
      var dagenTekst = _recEdit.zin(_recEdit.pgettext('opsomming', '%(reeks)s en %(laatste)s'), {
        reeks: labels.slice(0, -1).join(', '),
        laatste: labels[labels.length - 1],
      });
      return _recEdit.zin(
        _recEdit.gettext('Je eenmalige aanpassingen voor %(dagen)s vervallen, want die dagen zijn geen levering meer.'),
        { dagen: dagenTekst }
      );
    },

    // Melding na opslaan als er een bestelling klaarstond (`klaarstaande` uit het
    // antwoord). Hele zinnen met placeholder (ADR-0010); `datum_tekst` en `reden`
    // levert de server al in de taal van de klant (61T010).
    klaarstaandeToast: function (klaar, volgendeRun) {
      if (klaar.toegepast) {
        return _recEdit.zin(_recEdit.gettext('Opgeslagen. Ook je bestelling van %(dag)s is aangepast.'), {
          dag: klaar.datum_tekst,
        });
      }
      var waarden = { dag: klaar.datum_tekst, reden: klaar.reden };
      if (!volgendeRun) {
        return _recEdit.zin(
          _recEdit.gettext('Opgeslagen. Je bestelling van %(dag)s blijft zoals hij was (%(reden)s). Dit geldt vanaf de keer erna.'),
          waarden
        );
      }
      waarden.vanaf = _recEdit.dagInZin(volgendeRun, true);
      return _recEdit.zin(
        _recEdit.gettext('Opgeslagen. Je bestelling van %(dag)s blijft zoals hij was (%(reden)s). Dit geldt vanaf %(vanaf)s.'),
        waarden
      );
    },

    // Wat er gebeurt als de klant nu opslaat. Staat de bestelling van deze
    // periode al klaar, dan verhuist die mee naar de gekozen dag; zit hij al in
    // de bakkerij, dan blijft hij staan en gaat alleen de afspraak mee. De klant
    // hoort dat te lezen voor hij opslaat, niet erna.
    dateHint: function () {
      if (!this.selectedDate) return _recEdit.gettext('Kies een geldige dag');
      // Alleen producten of locatie gewijzigd bij een klaarstaande bestelling: de
      // melding boven Opslaan zegt al welke bestelling het raakt, niet twee datums.
      if (this.leveringMelding && !this.dateDirty() && !this.frequencyDirty()) return '';
      // De afweging hieronder gebruikt de huidige eerstvolgende keer. Wijzigt de
      // klant in dezelfde bewerking ook de frequentie, dan verschuift die keer
      // en kan de uitkomst een andere zijn. Dan niets beloven wat we niet
      // kunnen waarmaken.
      if (this.frequencyDirty()) {
        // Keuze 3 okt (1a): wat al klaarstaat blijft op zijn dag; het nieuwe
        // ritme begint daarna, op de gekozen dag of de eerste dag dat het afhaalpunt open is.
        if (!this.dateDirty()) {
          return _recEdit.gettext('Een bestelling die al klaarstaat blijft gewoon staan. Het nieuwe ritme begint daarna.');
        }
        return _recEdit.zin(
          _recEdit.gettext('Je nieuwe ritme begint op %(datum)s. Een bestelling die al klaarstaat blijft gewoon staan.'),
          { datum: this.selectedDateLabel() }
        );
      }
      var pending = this.pendingRunForSelectedDate();
      if (!pending) return _recEdit.zin(_recEdit.gettext('Geldt vanaf %(datum)s'), { datum: this.selectedDateLabel() });
      var waarden = {
        oud: window.CalendarUtils.formatDateLabelTaal(pending.run_date),
        nieuw: this.selectedDateLabel(),
        dag: this.weekdayName(this.selectedDate),
      };
      if (pending.run_date === this.selectedDate) {
        return _recEdit.zin(_recEdit.gettext('Je bestelling van %(oud)s staat al klaar op deze dag. Vanaf nu is %(dag)s je vaste dag.'), waarden);
      }
      if (pending.movable) {
        return _recEdit.zin(_recEdit.gettext('Je bestelling van %(oud)s verhuist mee naar %(nieuw)s. Vanaf nu is %(dag)s je vaste dag.'), waarden);
      }
      return _recEdit.zin(
        _recEdit.gettext('Je bestelling van %(oud)s staat al in de bakkerij en blijft op die dag. Vanaf de keer erna is %(dag)s je vaste dag.'),
        waarden
      );
    },

    // ---- Lijn-edit ----

    incQty: function (idx) { this.lines[idx].quantity++; },
    decQty: function (idx) { if (this.lines[idx].quantity > 1) this.lines[idx].quantity--; },
    removeLine: function (idx) { this.lines.splice(idx, 1); },

    // ---- Wijzig-detectie (alle als methods voor Object.assign-spread reactiviteit) ----

    linesDirty: function () {
      return JSON.stringify(this.lines.map(function (l) { return [l.product_id, l.quantity]; }))
        !== JSON.stringify(this.initialSnap);
    },

    dateDirty: function () {
      return this.selectedDate !== this.currentNextRunDate;
    },

    locationDirty: function () {
      // Een bezorgafspraak heeft geen afhaalpunt, dus allebei de waarden zijn
      // null. parseInt(null) is NaN, en NaN !== NaN is altijd waar: het paneel
      // meldde dan "1 wijziging" zonder wijziging en stuurde bij opslaan een
      // lege locatie mee, waar de serializer op afknapte. Daarmee sneuvelde ook
      // alles wat de klant wél had gewijzigd.
      var gekozen = parseInt(this.selectedLocationId, 10);
      var huidig = parseInt(this.currentLocationId, 10);
      if (isNaN(gekozen) && isNaN(huidig)) return false;
      return gekozen !== huidig;
    },

    pendingCount: function () {
      var n = 0;
      if (this.frequencyDirty()) n++;
      if (this.dateDirty()) n++;
      if (this.locationDirty()) n++;
      if (this.linesDirty()) n++;
      return n;
    },

    canSave: function () {
      if (this.saving || this.pendingCount() === 0 || this.lines.length === 0) return false;
      // selectedDate moet ingevuld zijn (kan leeggehaald worden door locatie-switch
      // als oude datum niet meer past op nieuwe locatie).
      if (!this.selectedDate) return false;
      // Cross-field validatie aan frontend-zijde (matched server fail-closed)
      if (this.selectedFrequency === 'specific_weekdays' && this.selectedWeekdayMask.length === 0) return false;
      if (this.selectedFrequency === 'custom_interval') {
        var d = parseInt(this.selectedIntervalDays, 10);
        if (isNaN(d) || d < 1 || d > 365) return false;
      }
      return true;
    },

    // ---- Opslaan: één call naar /wijzig/ (PLAN_HERHALING_WIJZIGEN_BAKKER) ----
    // Vroeger vier losse calls na elkaar; bij de eerste fout bleef staan wat al
    // gelukt was. Nu doet de server alles of niets en stuurt hij de klant één
    // mail. Geen `mail_klant`: voor de klant beslist de server altijd "mail".

    // Zet het bestelnummer uit de Wijzig-melding erbij als die melding er stond.
    metLevering: function (payload) {
      if (this.leveringMelding) payload.klaarstaande_order = this.leveringOrder;
      return payload;
    },

    // Alleen wat veranderde. Regels als product en aantal: de server houdt de
    // opties en tekst van bestaande regels vast (COMMIT_01).
    wijzigPayload: function () {
      var payload = {};
      if (this.locationDirty()) payload.pickup_location_id = parseInt(this.selectedLocationId, 10);
      if (this.frequencyDirty()) {
        var ritme = { frequency: this.selectedFrequency };
        if (this.selectedFrequency === 'specific_weekdays') {
          ritme.weekday_mask = this.selectedWeekdayMask.slice();
        }
        if (this.selectedFrequency === 'custom_interval') {
          ritme.interval_days = parseInt(this.selectedIntervalDays, 10);
        }
        payload.ritme = ritme;
      }
      if (this.dateDirty()) payload.pickup_date = this.selectedDate;
      if (this.linesDirty()) {
        // Met het id van een bestaande regel: de server koppelt precies die regel
        // (twee regels van hetzelfde product, koude blik 3 okt). Nieuw = zonder id.
        payload.lines = this.lines.map(function (l) {
          var regel = { product_id: l.product_id, quantity: l.quantity };
          if (l.line_id) regel.line_id = l.line_id;
          return regel;
        });
      }
      return this.metLevering(payload);
    },

    saveAll: function () {
      if (!this.canSave()) return;
      this.saving = true;
      this.error = '';
      var self = this;
      _recApiCall('/api/order-schedules/' + self.scheduleId + '/wijzig/', self.wijzigPayload())
        .then(function (r) {
          if (!r.ok) {
            return _recFormatError(r).then(function (msg) { throw new Error(msg); });
          }
          return r.json();
        })
        .then(function (body) {
          // Het antwoord zegt of de bestelling die al klaarstond is meeverhuisd of
          // toch is blijven staan (moved_order/stuck_order, zoals de datum-call).
          self.toast = self.saveToast(body);
          var wacht = 900;
          var klaar = body && body.klaarstaande;
          if (klaar) {
            // Zeg wat er geraakt is: ook de klaarstaande, of alleen vanaf de keer erna.
            self.toast = self.klaarstaandeToast(klaar, body.volgende_levering || body.next_run_date);
            wacht = klaar.toegepast ? 2500 : 6000;
          }
          // Eenmalige aanpassingen die door deze wijziging vervielen (COMMIT_15).
          var vervallen = (body.veranderingen || []).filter(function (v) {
            return v.onderdeel === 'uitzondering_vervallen';
          });
          if (vervallen.length) {
            self.toast += ' ' + self.vervallenZin(vervallen[0].oud || []);
            wacht = 6000;
          }
          setTimeout(function () { window.location.reload(); }, wacht);
        })
        .catch(function (err) { self.error = err.message || _recEdit.gettext('Opslaan mislukt.'); })
        .finally(function () { self.saving = false; });
    },
  });
};
