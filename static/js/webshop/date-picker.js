/**
 * Date Picker — sticky date bar with dropdown/drawer.
 *
 * Reads ?date= and ?location= from URL on init.
 * Dispatches 'date-changed' event when date changes.
 * Uses CalendarUtils for calendar rendering.
 */
document.addEventListener('alpine:init', function () {
  // Teksten in de paginataal (49T001): hele zinnen met benoemde placeholders; zonder
  // catalogus blijft alles woordelijk NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (s) { return s; };
  var pgettext = typeof dj.pgettext === 'function' ? dj.pgettext : function (c, s) { return s; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }
  function isNl() {
    return (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().indexOf('nl') === 0;
  }

  Alpine.data('datePicker', function () {
    return {
      isOpen: false,
      selectedDate: '',
      selectedLocation: null,
      locCollapsed: false,
      availableDates: [],
      closedDates: [],
      productBlocks: [],
      cartProducts: [],
      cartConflict: false,
      locations: [],
      calMonth: new Date().getMonth(),
      calYear: new Date().getFullYear(),
      isUrgent: false,
      voordeurVraag: false,
      _voorstelDag: '',  // eerste getoetste dag waarop het hele mandje past (server)  // paneel geopend door de voordeur (voordeur.js): kop "Voor welke dag?"
      _laadNr: 0,  // volgnummer van _loadAvailableDates; een ouder antwoord telt niet
      _cutoffTime: null,
      _orderCutoffDays: 1,
      _cutoffDateStr: '',
      isBusiness: false,

      async init() {
        // Read URL params
        var params = new URLSearchParams(window.location.search);
        this.selectedDate = params.get('date') || '';
        this.selectedLocation = params.get('location') || null;
        this.isBusiness = this.$el.dataset.customerType === 'business';

        // Load config
        await this._loadConfig();
        await this._loadAvailableDates();

        // Dag uit de URL (startpagina -> /assortiment/?date=...) ook bewaren: zonder
        // klik in de datumbalk schreef niemand checkout_preselect, en kwam de checkout
        // via het cart-icoon of /bestellen/ uit op de vroegste dag (E2E 13 okt).
        // Ook bij terugkeer uit de bfcache: de checkout ruimt de sleutel op na gebruik.
        var self = this;
        if (this.selectedDate) this._bewaarDag();
        window.addEventListener('pageshow', function (e) {
          if (e.persisted && self.selectedDate) self._bewaarDag();
        });

        // Collapse if location already selected
        if (this.selectedLocation && this.locations.length > 1) {
          this.locCollapsed = true;
        }

        // Navigate calendar to selected or first available date
        this._navigateToDate();
        this._checkUrgency();

        // Herlaad de agenda wanneer het mandje wijzigt (#19): de beschikbare
        // dagen hangen af van de mandje-producten. Pas na een korte stilte: elke
        // klik op + is een cart-updated, en een groothandelsklant die tientallen
        // broden aanklikt liep anders tegen de rate-limit aan (5 okt 2026).
        // Wachtend product van de voordeur kwam of ging: de dagen opnieuw toetsen.
        window.addEventListener('voordeur-los', function () {
          self._loadAvailableDates().then(function () { self._navigateToDate(); });
        });

        var reloadTimer = null;
        window.addEventListener('cart-updated', function () {
          clearTimeout(reloadTimer);
          reloadTimer = setTimeout(function () {
            self._loadAvailableDates().then(function () {
              self._navigateToDate();
            });
          }, 400);
        });
      },

      async _loadConfig() {
        try {
          var locResp = await fetch('/api/pickup-locations/');
          if (locResp.ok) {
            this.locations = await locResp.json();
          }
          var cfgResp = await fetch('/api/checkout-config/');
          if (cfgResp.ok) {
            var cfg = await cfgResp.json();
            this._cutoffTime = cfg.cutoff_time || null;
            this._orderCutoffDays = cfg.order_cutoff_days != null ? cfg.order_cutoff_days : 1;
          }
          // Auto-select single location
          if (this.locations.length === 1 && !this.selectedLocation) {
            this.selectedLocation = String(this.locations[0].id);
          }
        } catch (e) { /* ignore */ }
      },

      async _loadAvailableDates() {
        var url = '/api/available-dates/?with_closed=1';
        if (this.selectedLocation) {
          url += '&location=' + this.selectedLocation;
        }
        // Mandje-producten meesturen (#19) zodat de agenda dagen filtert die niet
        // bij de hele kar passen. Lege kar -> geen param -> huidig gedrag.
        // Alleen het laatste antwoord telt: de voordeur laadt opnieuw met het wachtende
        // product terwijl de eerste lading (zonder) nog onderweg kan zijn.
        var nr = this._laadNr = (this._laadNr || 0) + 1;
        var productsParam = CartAvailability.productsParam();
        if (productsParam) {
          url += '&products=' + encodeURIComponent(productsParam);
          // Aantallen erbij: dagen waarop dit mandje niet past komen als "vol" terug.
          var aantallen = CartAvailability.aantallenParam();
          if (aantallen) url += '&aantallen=' + encodeURIComponent(aantallen);
        }
        try {
          var resp = await fetch(url);
          // Fail-open: bij een gefaalde call de vorige lijst behouden en GEEN
          // vals conflict zetten (order_create blijft de harde vangrail).
          if (!resp.ok) return;
          var data = await resp.json();
          if (nr !== this._laadNr) return;
          this.availableDates = data.available_dates || [];
          this.closedDates = data.closed_dates || [];
          this.productBlocks = data.product_blocks || [];
          this.cartProducts = data.cart_products || [];
          this.cartConflict = !!data.cart_conflict;
          CartAvailability.markeerVolleDagen(this, data, true);  // kiesbaar, met "vol"
          this._voorstelDag = data.voorstel_dag || '';
          CartAvailability.setStateFromResponse(data);
        } catch (e) { /* fail-open: behoud vorige staat */ }
      },

      /**
       * Stille keuze: de dag waar het hele mandje past (`voorstel_dag`; volle dagen
       * zijn hier kiesbaar). Zonder voorstel past niets op de getoetste dagen; een
       * dag daarna is nooit getoetst, dus dan gewoon de eerste open dag.
       */
      _eersteNietVol: function (dagen) {
        if (this._voorstelDag && dagen.indexOf(this._voorstelDag) >= 0) return this._voorstelDag;
        return dagen.length > 0 ? dagen[0] : '';
      },

      _navigateToDate: function () {
        var dateStr = this.selectedDate;
        if (!dateStr && this.availableDates.length > 0) {
          var first = this.availableDates[0];
          dateStr = typeof first === 'string' ? first : first.date;
        }
        if (dateStr) {
          var parts = dateStr.split('-');
          this.calMonth = parseInt(parts[1]) - 1;
          this.calYear = parseInt(parts[0]);
        }
      },

      _checkUrgency: function () {
        if (!this.selectedDate || !this._cutoffTime) {
          this.isUrgent = false;
          this._cutoffDateStr = '';
          return;
        }
        // Calculate the actual cutoff date for the selected delivery date
        // cutoff date = selectedDate - order_cutoff_days
        try {
          var selParts = this.selectedDate.split('-');
          var selDate = new Date(parseInt(selParts[0]), parseInt(selParts[1]) - 1, parseInt(selParts[2]));
          selDate.setDate(selDate.getDate() - this._orderCutoffDays);
          // Format cutoff date as YYYY-MM-DD for comparison
          var cy = selDate.getFullYear();
          var cm = String(selDate.getMonth() + 1);
          var cd = String(selDate.getDate());
          if (cm.length < 2) cm = '0' + cm;
          if (cd.length < 2) cd = '0' + cd;
          this._cutoffDateStr = cy + '-' + cm + '-' + cd;

          var now = new Date();
          var todayStr = now.getFullYear() + '-' +
            String(now.getMonth() + 1).replace(/^(\d)$/, '0$1') + '-' +
            String(now.getDate()).replace(/^(\d)$/, '0$1');

          if (this._cutoffDateStr === todayStr) {
            // Cutoff is today — check if within 4 hours
            var timeParts = this._cutoffTime.split(':');
            var cutoff = new Date();
            cutoff.setHours(parseInt(timeParts[0]), parseInt(timeParts[1]), 0, 0);
            var diff = cutoff.getTime() - now.getTime();
            this.isUrgent = diff > 0 && diff < 4 * 60 * 60 * 1000;
          } else {
            this.isUrgent = false;
          }
        } catch (e) {
          this.isUrgent = false;
          this._cutoffDateStr = '';
        }
      },

      get barLabel() {
        if (!this.isBusiness && !this.hasLocation && this.locations.length > 1) {
          return gettext('Kies een locatie en datum');
        }
        if (!this.selectedDate) {
          return gettext('Kies een datum voor beschikbaarheid');
        }
        var label = zin(gettext('Je bestelt voor %(datum)s'), {
          datum: CalendarUtils.formatDateLabelTaal(this.selectedDate)
        });
        // Find location name
        var locName = '';
        if (this.selectedLocation) {
          for (var i = 0; i < this.locations.length; i++) {
            if (String(this.locations[i].id) === String(this.selectedLocation)) {
              locName = this.locations[i].name;
              break;
            }
          }
        }
        // Alleen bij een naderende deadline (laatste 4 uur) een tweede zin; een
        // deadline verder weg ("Bestel voor wo 23 dec 18:00") las als een tweede
        // datum naast de afhaaldag en is weggehaald (productowner, 20 dec 2026).
        var heeftDeadline = this._cutoffDateStr && this._cutoffTime && this._orderCutoffDays > 0;
        if (this.isUrgent && this._cutoffTime) {
          label += ' \u00b7 ' + zin(gettext('Nog tot %(tijd)s te bestellen'), { tijd: this._cutoffTime.slice(0, 5) });
        } else if (locName && !heeftDeadline) {
          label += ' \u00b7 ' + zin(gettext('Afhalen bij %(naam)s'), { naam: locName });
        }
        return label;
      },

      get calTitle() {
        return CalendarUtils.calendarTitle(this.calMonth, this.calYear);
      },

      get calDays() {
        // Voeg de product-blokkades (#19) toe aan de gesloten dagen, zodat ze
        // als rode dag met reden renderen via het bestaande closed-pad.
        var closed = this.closedDates.concat(
          CartAvailability.blocksToClosedDates(this.productBlocks)
        );
        return CalendarUtils.buildCalendarMonth(
          this.calYear, this.calMonth, this.availableDates, this.selectedDate, closed
        );
      },

      get conflictBannerText() {
        return gettext('Deze producten kunnen niet op dezelfde dag worden afgehaald. Plaats ze als aparte bestellingen of haal een product weg.');
      },

      get cartRestrictions() {
        // Zachte uitleg (#19): per beperkt product op welke dagen het wél kan.
        // Alleen tonen als de kar nog KAN (geen conflict; dan draagt de banner de
        // uitleg) en er daadwerkelijk dagen rood zijn door producten.
        if (this.cartConflict || this.productBlocks.length === 0) return [];
        var out = [];
        for (var i = 0; i < this.cartProducts.length; i++) {
          var p = this.cartProducts[i];
          if (CartAvailability.nogNietBestelbaar(p)) {
            out.push({
              name: p.name,
              tekst: zin(gettext('%(naam)s is te bestellen vanaf %(datum)s.'), {
                naam: p.name, datum: CartAvailability.datumDagMaand(p.available_from)
              })
            });
          } else if (p.available_days && p.available_days.length) {
            // Hele zin per product; de productnaam blijft letterlijk.
            out.push({
              name: p.name,
              tekst: zin(gettext('%(naam)s is alleen te bestellen op %(dagen)s.'), {
                naam: p.name, dagen: CartAvailability.formatDaysTaal(p.available_days, 'en')
              })
            });
          }
        }
        return out;
      },

      get cartRemoveHint() {
        return this.cartRestrictions.length > 1
          ? gettext('Verwijder een product uit je mandje indien je op een andere dag wil bestellen.')
          : gettext('Verwijder dit product uit je mandje indien je op een andere dag wil bestellen.');
      },

      get canGoPrevMonth() {
        var now = new Date();
        var current = new Date(now.getFullYear(), now.getMonth(), 1);
        var viewing = new Date(this.calYear, this.calMonth, 1);
        return viewing > current;
      },

      toggle: function () {
        this.isOpen = !this.isOpen;
      },

      /** `open-date-picker`: bij de voordeur de dagen toetsen mét het wachtende product. */
      openGevraagd: function (detail) {
        var self = this;
        this.voordeurVraag = !!(detail && detail.voordeur);
        if (!this.isOpen) this.toggle();
        if (this.voordeurVraag) {
          this._loadAvailableDates().then(function () { self._navigateToDate(); });
        }
      },

      selectDate: function (dateStr) {
        if (!dateStr) return;
        this.selectedDate = dateStr;
        this.isOpen = false;
        this._checkUrgency();
        this._updateUrl();
        // Dispatch event for webshop component to reload products
        window.dispatchEvent(new CustomEvent('date-changed', {
          detail: { date: dateStr, location: this.selectedLocation }
        }));
      },

      get hasLocation() {
        return this.isBusiness || !!this.selectedLocation;
      },

      selectLocation: function (locId) {
        var self = this;
        this.selectedLocation = locId;
        this.locCollapsed = true;
        this._loadAvailableDates().then(function () {
          var availDateStrs = self.availableDates.map(function (d) {
            return typeof d === 'string' ? d : d.date;
          });
          if (self.selectedDate && availDateStrs.indexOf(self.selectedDate) === -1) {
            self.selectedDate = self._eersteNietVol(availDateStrs);
          }
          self._navigateToDate();
          self._checkUrgency();
          if (self.selectedDate) {
            window.dispatchEvent(new CustomEvent('date-changed', {
              detail: { date: self.selectedDate, location: self.selectedLocation }
            }));
          }
        });
        this._updateUrl();
      },

      resetLocation: function () {
        this.selectedLocation = null;
        this.locCollapsed = false;
        this.selectedDate = '';
        this.availableDates = [];
        this._updateUrl();
        window.dispatchEvent(new CustomEvent('date-changed', {
          detail: { date: '', location: null }
        }));
      },

      prevMonth: function () {
        if (!this.canGoPrevMonth) return;
        this.calMonth--;
        if (this.calMonth < 0) {
          this.calMonth = 11;
          this.calYear--;
        }
      },

      nextMonth: function () {
        this.calMonth++;
        if (this.calMonth > 11) {
          this.calMonth = 0;
          this.calYear++;
        }
      },

      handleCheckoutRequested: function () {
        // Alleen recepten: geen dag en geen afhaalpunt nodig, meteen naar de checkout.
        if (CartAvailability.alleenRecepten()) {
          window.location.href = this.$el.dataset.checkoutUrl || '/bestellen/';
          return;
        }
        if (!this.selectedDate) {
          if (!this.isOpen) this.toggle();
          return;
        }
        // Require location only when multiple locations exist, none selected, and not business
        if (!this.isBusiness && this.locations.length > 1 && !this.selectedLocation) {
          if (!this.isOpen) this.toggle();
          return;
        }
        // Save checkout params to localStorage as fallback (Safari/Cmd+click edge cases)
        try {
          localStorage.setItem('checkout_preselect', JSON.stringify({
            date: this.selectedDate,
            location: this.selectedLocation,
            fulfilment: 'pickup'
          }));
        } catch (e) { /* ignore */ }
        var baseUrl = this.$el.dataset.checkoutUrl || '/bestellen/';
        var url = baseUrl + '?date=' + encodeURIComponent(this.selectedDate);
        if (this.selectedLocation) {
          url += '&location=' + encodeURIComponent(this.selectedLocation);
        }
        url += '&fulfilment=pickup';
        window.location.href = url;
      },

      _updateUrl: function () {
        var url = new URL(window.location);
        if (this.selectedDate) {
          url.searchParams.set('date', this.selectedDate);
        } else {
          url.searchParams.delete('date');
        }
        if (this.selectedLocation) {
          url.searchParams.set('location', String(this.selectedLocation));
        } else {
          url.searchParams.delete('location');
        }
        history.pushState({}, '', url.toString());
        this._bewaarDag();
      },

      // Bewaar de keuze ook in localStorage zodat élke route naar de checkout
      // (ook het cart-icoon -> /winkelwagen/ -> redirect, zonder URL-params)
      // de dag overneemt en niet opnieuw vraagt. De dag wordt óók zonder
      // afhaallocatie bewaard, zodat bezorg/zakelijke klanten (geen locatie)
      // hun dag niet verliezen; locatie gaat mee indien bekend.
      _bewaarDag: function () {
        try {
          if (this.selectedDate) {
            localStorage.setItem('checkout_preselect', JSON.stringify({
              date: this.selectedDate,
              location: this.selectedLocation ? String(this.selectedLocation) : null,
              fulfilment: 'pickup'
            }));
          } else {
            localStorage.removeItem('checkout_preselect');
          }
        } catch (e) { /* ignore */ }
      }
    };
  });
});
