/**
 * Kassa-datumkiezer — dunne Alpine-wrapper rond de gedeelde CalendarUtils.
 *
 * Vervangt de native <input type="date"> in het "Nieuwe bestelling"-formulier
 * (afhaal + bezorg). Bouwt GEEN eigen kalender-engine: het maand-grid en de
 * gesloten-dagen-logica komen uit window.CalendarUtils (gedeeld met de webshop).
 * Geen webshop-koppeling (geen URL-params, geen cart-event); communiceert de
 * keuze met het bestelformulier via een 'date-selected'-event {field, dateStr}.
 *
 * Fetch: /api/available-dates/?with_closed=1 op de kassa-host (COMMIT_1), zonder
 * locatie-param (union van alle open-dagen); de per-locatie-precisie loopt via
 * de tijdslot-stap + de place-order-validatie als vangnet.
 *
 * Browser-baseline: Safari 14 (ES5-stijl: var/function, geen arrow/optional chaining).
 */

window.kassaDatePicker = function (config) {
    config = config || {};

    // Vertaling uit de catalogus; zonder catalogus blijft de Nederlandse bron staan.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    return {
        field: config.field === 'delivery' ? 'delivery' : 'pickup',
        isOpen: false,
        loading: false,
        loaded: false,
        loadError: false,
        availableDates: [], // [{date, day}] uit /api/available-dates/
        closedDates: [], // [{date, reason}]
        selectedDate: '', // 'YYYY-MM-DD'
        viewYear: 0,
        viewMonth: 0, // 0-based (JS-conventie, zoals CalendarUtils)

        init: function () {
            var now = new Date();
            this.viewYear = now.getFullYear();
            this.viewMonth = now.getMonth();
        },

        // Maand-grid via de gedeelde engine (geen eigen logica).
        get calDays() {
            return window.CalendarUtils.buildCalendarMonth(
                this.viewYear,
                this.viewMonth,
                this.availableDates,
                this.selectedDate,
                this.closedDates
            );
        },

        get calTitle() {
            var t = window.CalendarUtils.calendarTitle(this.viewMonth, this.viewYear);
            return t.charAt(0).toUpperCase() + t.slice(1);
        },

        get hasDates() {
            return this.availableDates.length > 0;
        },

        get canGoPrevMonth() {
            var first = this._firstAvailableIndex();
            return first !== null && this._viewIndex() > first;
        },

        get canGoNextMonth() {
            var last = this._lastAvailableIndex();
            return last !== null && this._viewIndex() < last;
        },

        toggle: function () {
            this.isOpen = !this.isOpen;
            if (this.isOpen && !this.loaded && !this.loading) {
                this.fetchDates();
            }
        },

        prevMonth: function () {
            if (!this.canGoPrevMonth) return;
            if (this.viewMonth === 0) {
                this.viewMonth = 11;
                this.viewYear -= 1;
            } else {
                this.viewMonth -= 1;
            }
        },

        nextMonth: function () {
            if (!this.canGoNextMonth) return;
            if (this.viewMonth === 11) {
                this.viewMonth = 0;
                this.viewYear += 1;
            } else {
                this.viewMonth += 1;
            }
        },

        selectDate: function (dateStr) {
            this.selectedDate = dateStr;
            this.isOpen = false;
            this.$dispatch('date-selected', { field: this.field, dateStr: dateStr });
        },

        fieldLabel: function () {
            if (this.selectedDate) {
                return window.CalendarUtils.formatDateLabelTaal(this.selectedDate);
            }
            return this.field === 'pickup' ? gettext('Kies afhaaldatum') : gettext('Kies bezorgdatum');
        },

        emptyLabel: function () {
            return this.field === 'pickup'
                ? gettext('Geen afhaaldagen beschikbaar')
                : gettext('Geen bezorgdagen beschikbaar');
        },

        // Alleen gesloten dagen krijgen een woord-label ("dicht"); vandaag en
        // gekozen herken je al aan de rand/vulling (+ de legenda), en de langere
        // woorden passen niet in een smalle dagcel. De aria-label houdt de
        // volledige status voor schermlezers (zie dayAriaLabel).
        dayTag: function (day) {
            if (day.empty) return '';
            if (day.isClosed) return gettext('dicht');
            return '';
        },

        dayAriaLabel: function (day) {
            if (day.empty) return '';
            var label = window.CalendarUtils.formatDateLabelTaal(day.dateStr);
            if (day.isSelected) return zin(gettext('%(datum)s (gekozen)'), { datum: label });
            if (day.isClosed) {
                return day.closedReason
                    ? zin(gettext('%(datum)s (gesloten, %(reden)s)'), { datum: label, reden: day.closedReason })
                    : zin(gettext('%(datum)s (gesloten)'), { datum: label });
            }
            if (!day.isAvailable) return zin(gettext('%(datum)s (niet beschikbaar)'), { datum: label });
            return label;
        },

        fetchDates: function () {
            var self = this;
            this.loading = true;
            this.loadError = false;
            fetch('/api/available-dates/?with_closed=1', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    if (!data) {
                        self.loadError = true;
                        return;
                    }
                    self.availableDates = Array.isArray(data.available_dates) ? data.available_dates : [];
                    self.closedDates = Array.isArray(data.closed_dates) ? data.closed_dates : [];
                    self.loaded = true;
                    self._jumpToFirstAvailable();
                })
                .catch(function () { self.loadError = true; })
                .finally(function () { self.loading = false; });
        },

        // Het bestelformulier reset (newOrder) -> de eigen scope mee resetten.
        reset: function () {
            this.selectedDate = '';
            this.isOpen = false;
        },

        // ── interne helpers ───────────────────────────────────
        _viewIndex: function () {
            return this.viewYear * 12 + this.viewMonth;
        },

        _monthIndexOf: function (dateStr) {
            var p = dateStr.split('-');
            return parseInt(p[0], 10) * 12 + (parseInt(p[1], 10) - 1);
        },

        _firstAvailableIndex: function () {
            var min = null;
            for (var i = 0; i < this.availableDates.length; i++) {
                var idx = this._monthIndexOf(this.availableDates[i].date);
                if (min === null || idx < min) min = idx;
            }
            return min;
        },

        _lastAvailableIndex: function () {
            var max = null;
            for (var i = 0; i < this.availableDates.length; i++) {
                var idx = this._monthIndexOf(this.availableDates[i].date);
                if (max === null || idx > max) max = idx;
            }
            return max;
        },

        // Spring naar de maand van de eerste beschikbare datum (bv. einde maand
        // zonder open dagen meer -> direct de volgende maand tonen).
        _jumpToFirstAvailable: function () {
            var first = window.CalendarUtils.getNextAvailableDate(this.availableDates);
            if (first) {
                var p = first.split('-');
                this.viewYear = parseInt(p[0], 10);
                this.viewMonth = parseInt(p[1], 10) - 1;
            }
        }
    };
};
