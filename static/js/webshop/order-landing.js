/**
 * Order Landing Page — Alpine.js component
 *
 * Lets customer pick a date and location before browsing products.
 * Uses CalendarUtils for calendar rendering and available-dates API.
 */
document.addEventListener('alpine:init', function () {
  // Teksten in de paginataal (49T022): hele zinnen met benoemde placeholders; zonder
  // catalogus blijft alles woordelijk NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (s) { return s; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  Alpine.data('orderLanding', function (customerType, customerFirstName) {
    return {
      customerType: customerType || 'anonymous',
      customerFirstName: customerFirstName || '',
      availableDates: [],
      closedDates: [],
      locations: [],
      selectedDate: '',
      selectedLocation: null,
      locCollapsed: false,
      calMonth: new Date().getMonth(),
      calYear: new Date().getFullYear(),
      welcomeName: '',
      faqOpen: false,
      faqOpenIndex: -1,
      faqItems: [],

      // Login modal state (alleen actief voor anonymous users)
      loginOpen: false,
      loginEmail: '',
      loginPassword: '',
      loginError: '',
      loginLoading: false,
      loginNextUrl: '',
      // Brood vanaf een winkelpagina: na dag en afhaalpunt opent dit product.
      deeplinkProduct: '',
      deeplinkVariant: '',

      async init() {
        this._loadFaqItems();
        var product = (this.$el.dataset && this.$el.dataset.product) || '';
        this.deeplinkProduct = /^[0-9]+$/.test(product) ? product : '';
        var variant = (this.$el.dataset && this.$el.dataset.variant) || '';
        this.deeplinkVariant = this.deeplinkProduct && /^[0-9]+$/.test(variant) ? variant : '';
        // Login modal: next-URL = huidige page zodat klant na inloggen terugkomt
        this.loginNextUrl = window.location.pathname + window.location.search;
        // Check returning customer
        try {
          var name = localStorage.getItem('customerName');
          var remember = localStorage.getItem('rememberMe');
          if (remember && name) {
            this.welcomeName = name.split(' ')[0];
          }
        } catch (e) { /* localStorage unavailable */ }

        // Het cadeau uit de deeplink komt na een quote in het mandje: dagen opnieuw ophalen.
        var self = this;
        window.addEventListener('cart-updated', function () {
          if (self.customerType === 'business' || self.selectedLocation) self._loadAvailableDates();
        });

        if (this.customerType === 'business') {
          // Business customers skip location selection entirely
          await this._loadAvailableDates();
        } else {
          // Load locations from JSON in page (or fetch)
          await this._loadLocations();

          // Auto-select single location and load its dates
          if (this.locations.length === 1) {
            this.selectedLocation = this.locations[0].id;
            await this._loadAvailableDates();
          }
        }
      },

      async _loadLocations() {
        try {
          var resp = await fetch('/api/pickup-locations/');
          if (resp.ok) {
            this.locations = await resp.json();
          }
        } catch (e) { /* ignore */ }
      },

      async _loadFaqItems() {
        try {
          var resp = await fetch('/api/faq/order-page/');
          if (resp.ok) {
            var items = await resp.json();
            this.faqItems = items.map(function (item) {
              return { q: item.question, a: item.answer };
            });
          }
        } catch (e) { /* ignore — FAQ is niet kritiek */ }
      },

      async _loadAvailableDates() {
        var url = '/api/available-dates/?with_closed=1';
        if (this.selectedLocation) {
          url += '&location=' + this.selectedLocation;
        }
        // Het cadeau uit de deeplink telt mee: alleen dagen waarop het gebakken wordt.
        if (window.CartAvailability) url = CartAvailability.appendProducts(url);
        try {
          var resp = await fetch(url);
          if (!resp.ok) return;
          var data = await resp.json();
          this.availableDates = data.available_dates || [];
          this.closedDates = data.closed_dates || [];

          // Navigate calendar to first available date
          if (this.availableDates.length > 0) {
            var first = this.availableDates[0];
            var dateStr = typeof first === 'string' ? first : first.date;
            var parts = dateStr.split('-');
            this.calMonth = parseInt(parts[1]) - 1;
            this.calYear = parseInt(parts[0]);
          }
        } catch (e) { /* ignore */ }
      },

      _selectSmartDefault: function () {
        try {
          var lastWeekday = localStorage.getItem('lastChosenWeekday');
          var preferredDay = lastWeekday !== null ? parseInt(lastWeekday) : undefined;
          var best = CalendarUtils.getNextAvailableDate(this.availableDates, preferredDay);
          if (best) {
            this.selectedDate = best;
          }
        } catch (e) { /* localStorage unavailable */ }
      },

      get greetingText() {
        // Server-side name for logged-in customers takes precedence
        var name = this.customerFirstName || this.welcomeName;
        if (name) return zin(gettext('Hoi %(naam)s!'), { naam: name });
        var hour = new Date().getHours();
        if (hour < 6) return gettext('Goedenacht!');
        if (hour < 12) return gettext('Goedemorgen!');
        if (hour < 18) return gettext('Goedemiddag!');
        return gettext('Goedenavond!');
      },

      get locKop() {
        return this.locCollapsed ? gettext('Afhaallocatie') : gettext('Waar wil je afhalen?');
      },

      get calTitle() {
        return CalendarUtils.calendarTitle(this.calMonth, this.calYear);
      },

      get calDays() {
        return CalendarUtils.buildCalendarMonth(
          this.calYear, this.calMonth, this.availableDates, this.selectedDate, this.closedDates
        );
      },

      get canGoPrevMonth() {
        var now = new Date();
        var current = new Date(now.getFullYear(), now.getMonth(), 1);
        var viewing = new Date(this.calYear, this.calMonth, 1);
        return viewing > current;
      },

      selectDate: function (dateStr) {
        if (!dateStr) return;
        this.selectedDate = dateStr;
        // Direct door naar assortiment
        this.goToAssortiment();
      },

      selectLocation: function (locId) {
        var self = this;
        this.selectedLocation = locId;
        this.locCollapsed = true;
        this.selectedDate = '';
        this._loadAvailableDates().then(function () {
          // Scroll naar kalender, locatie bovenin beeld
          self.$nextTick(function () {
            var cal = document.querySelector('.landing-section [class*="calendar"], .landing-section .calendar');
            if (cal) {
              cal.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }
          });
        });
      },

      resetLocation: function () {
        this.selectedLocation = null;
        this.locCollapsed = false;
        this.selectedDate = '';
        this.availableDates = [];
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

      get calendarVisible() {
        // Business customers always see the calendar (no location step)
        if (this.customerType === 'business') return true;
        return !!this.selectedLocation;
      },

      get canProceed() {
        if (!this.selectedDate) return false;
        if (this.customerType === 'business') return true;
        return !!this.selectedLocation;
      },

      get ctaLabel() {
        if (this.customerType !== 'business' && !this.selectedLocation) return gettext('Kies eerst een locatie');
        if (!this.selectedDate) return gettext('Kies een datum');
        return gettext('Bekijk assortiment');
      },

      get ctaUrl() {
        if (!this.canProceed) return '#';
        var url = '/assortiment/?date=' + this.selectedDate;
        if (this.selectedLocation) {
          url += '&location=' + this.selectedLocation;
        }
        if (this.deeplinkProduct) {
          url += '&product=' + this.deeplinkProduct;
          if (this.deeplinkVariant) url += '&variant=' + this.deeplinkVariant;
        }
        return url;
      },

      goToAssortiment: function () {
        if (!this.canProceed) return;

        // Save chosen weekday for smart default next time
        try {
          var parts = this.selectedDate.split('-');
          var d = new Date(parseInt(parts[0]), parseInt(parts[1]) - 1, parseInt(parts[2]));
          localStorage.setItem('lastChosenWeekday', String(d.getDay()));
        } catch (e) { /* ignore */ }

        window.location.href = this.ctaUrl;
      },

      async submitLogin() {
        if (this.loginLoading) return;
        this.loginLoading = true;
        this.loginError = '';

        var csrfInput = this.$root.querySelector('input[name=csrfmiddlewaretoken]');
        var csrfToken = csrfInput ? csrfInput.value : '';

        var formData = new FormData();
        formData.append('email', this.loginEmail);
        formData.append('password', this.loginPassword);
        formData.append('next', this.loginNextUrl);
        // Turnstile-token uit het door de widget geinjecteerde veld (leeg als geen widget).
        formData.append('turnstile_token', (document.querySelector('input[name="turnstile_token"]') || {}).value || '');
        formData.append('csrfmiddlewaretoken', csrfToken);

        try {
          var resp = await fetch('/account/login/', {
            method: 'POST',
            body: formData,
            credentials: 'same-origin',
            headers: { 'X-CSRFToken': csrfToken }
          });

          // Bij success doet de view een redirect (302) -> fetch volgt en geeft response.redirected = true
          if (resp.redirected) {
            window.location.href = resp.url;
            return;
          }

          // Geen redirect = error in response HTML. Parse de auth-error div.
          var html = await resp.text();
          var match = html.match(/<div class="auth-error">([^<]+)<\/div>/);
          this.loginError = match ? match[1].trim() : gettext('Onjuist e-mailadres of wachtwoord.');
        } catch (e) {
          this.loginError = gettext('Er ging iets mis. Probeer het opnieuw.');
        } finally {
          this.loginLoading = false;
        }
      }
    };
  });
});
