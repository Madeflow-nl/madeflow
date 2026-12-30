/**
 * Orders List — filter/periode/datum/sorteren/URL-state methodes
 *
 * Wordt via Object.assign in ordersListController (orders-list.js) gemengd; elke
 * methode draait met de controller als `this` (deelt from/to/statusOn/sort/...).
 * Apart gehouden zodat orders-list.js onder de ADR-0007-bestandsbackstop blijft
 * en de filter/datum-logica als één coherent blok leesbaar is.
 */
window.ordersListFilters = {
  // ═══════════════════════════════════════════════════════════════
  // PERIOD FILTERS
  // ═══════════════════════════════════════════════════════════════

  setPeriod: function (period) {
    this.actionFilter = '';

    if (period === 'custom') {
      this.showCustomDates = true;
      this.activePeriod = 'custom';
      if (this.customFrom && this.customTo) {
        this.from = this.customFrom;
        this.to = this.customTo;
        this.offset = 0;
        this.fetchItems();
      }
      return;
    }

    if (period === 'today') {
      var d = this._formatDate(new Date());
      this.from = d;
      this.to = d;
    } else if (period === 'week') {
      var range = this._getWeekRange();
      this.from = this._formatDate(range.start);
      this.to = this._formatDate(range.end);
    } else if (period === 'month') {
      var range = this._getMonthRange();
      this.from = this._formatDate(range.start);
      this.to = this._formatDate(range.end);
    } else if (period === 'all') {
      this.from = '';
      this.to = '';
    }
    this.activePeriod = period;
    this.showCustomDates = false;
    this.offset = 0;
    this.fetchItems();
  },

  applyCustomDates: function () {
    if (this.customFrom && this.customTo) {
      this.from = this.customFrom;
      this.to = this.customTo;
      this.activePeriod = 'custom';
      this.offset = 0;
      this.fetchItems();
    }
  },

  // Voltooi-herinnering: toon alle wachtende contante bestellingen,
  // venster-onafhankelijk (zelfde patroon als de action_required-filter).
  applyCodReminderFilter: function () {
    this.actionFilter = 'cod_ready_overdue';
    this.from = '';
    this.to = '';
    this.showAll = true;
    this.activePeriod = null;
    this.showCustomDates = false;
    this.offset = 0;
    this.fetchItems();
  },

  clearCodReminderFilter: function () {
    this.actionFilter = '';
    this.setPeriod('week');
  },

  onFilterChange: function () {
    this.offset = 0;
    this.fetchItems();
  },

  clearFilters: function () {
    this.statusOn = [];
    this.locationOn = [];
    this.showAll = false;
    this.actionFilter = '';
    this.showCustomDates = false;
    this.customFrom = '';
    this.customTo = '';
    this.sort = { key: 'pickup_date', order: 'desc' };
    this.offset = 0;
    this.setPeriod('week');
  },

  // ═══════════════════════════════════════════════════════════════
  // SORT
  // ═══════════════════════════════════════════════════════════════

  applySort: function (key, dir) {
    this.sort = { key: key, order: dir };
    this.offset = 0;
    this.fetchItems();
  },

  // ═══════════════════════════════════════════════════════════════
  // FILTERPANEEL (COMMIT_4) - sorteren (server) + status/locatie (server)
  // ═══════════════════════════════════════════════════════════════

  toggleFilterPanel: function () {
    this.filterPanelOpen = !this.filterPanelOpen;
  },

  // Sorteren = single-select; opnieuw kiezen van de actieve sleutel keert
  // de richting om. applySort doet de server-refetch (offset 0).
  setSort: function (key) {
    if (this.sort.key === key) {
      this.applySort(key, this.sort.order === 'asc' ? 'desc' : 'asc');
    } else {
      this.applySort(key, key === 'pickup_date' ? 'desc' : 'asc');
    }
  },
  sortIsActive: function (key) {
    return this.sort.key === key;
  },

  // Status/locatie = multi-select, server-side: elke toggle herlaadt de
  // volledige set (offset 0), zodat ook verborgen statussen (geannuleerd,
  // mislukt) verschijnen i.p.v. alleen de geladen pagina te filteren.
  toggleStatus: function (value) {
    var i = this.statusOn.indexOf(value);
    if (i === -1) this.statusOn.push(value);
    else this.statusOn.splice(i, 1);
    this.offset = 0;
    this.fetchItems();
  },
  statusIsOn: function (value) {
    return this.statusOn.indexOf(value) !== -1;
  },
  // value = pickup_location id (string), matcht de server-side id-filter.
  toggleLocation: function (value) {
    var i = this.locationOn.indexOf(value);
    if (i === -1) this.locationOn.push(value);
    else this.locationOn.splice(i, 1);
    this.offset = 0;
    this.fetchItems();
  },
  locationIsOn: function (value) {
    return this.locationOn.indexOf(value) !== -1;
  },

  clearPanelFilters: function () {
    this.statusOn = [];
    this.locationOn = [];
    this.offset = 0;
    // applySort herlaadt zelf; bij al-default sort expliciet herladen.
    if (this.sort.key !== 'pickup_date' || this.sort.order !== 'desc') {
      this.applySort('pickup_date', 'desc');
    } else {
      this.fetchItems();
    }
  },

  // Stipje op de filter-knop: aan zodra iets niet-default is.
  hasActiveFilter: function () {
    return this.statusOn.length > 0
      || this.locationOn.length > 0
      || this.sort.key !== 'pickup_date'
      || this.sort.order !== 'desc';
  },

  // ═══════════════════════════════════════════════════════════════
  // URL STATE & HISTORY
  // ═══════════════════════════════════════════════════════════════

  _onPopState: function () {
    var params = new URLSearchParams(window.location.search);
    this.statusOn = params.getAll('status');
    this.locationOn = params.getAll('pickup_location');
    this.showAll = params.get('show_all') === 'true';
    this.actionFilter = params.get('filter') || this.startFilter || '';

    if (params.get('sort')) this.sort.key = params.get('sort');
    if (params.get('dir')) this.sort.order = params.get('dir');

    var period = params.get('period');
    this.showCustomDates = false;
    if (this.actionFilter === 'action_required' || this.actionFilter === 'cod_ready_overdue' || this.actionFilter === 'per_post') {
      // Venster-onafhankelijke filters (zoals bij laden in orders-list.js).
      this.showAll = true;
      this.from = '';
      this.to = '';
      this.activePeriod = null;
    } else if (period === 'all') {
      this.from = '';
      this.to = '';
      this.activePeriod = 'all';
    } else if (period === 'today') {
      var d = this._formatDate(new Date());
      this.from = d;
      this.to = d;
      this.activePeriod = 'today';
    } else if (period === 'week') {
      var range = this._getWeekRange();
      this.from = this._formatDate(range.start);
      this.to = this._formatDate(range.end);
      this.activePeriod = 'week';
    } else if (period === 'month') {
      var range = this._getMonthRange();
      this.from = this._formatDate(range.start);
      this.to = this._formatDate(range.end);
      this.activePeriod = 'month';
    } else {
      this.from = params.get('from') || '';
      this.to = params.get('to') || '';
      if (this.from || this.to) {
        this.activePeriod = 'custom';
        this.customFrom = this.from;
        this.customTo = this.to;
        this.showCustomDates = true;
      } else {
        var range = this._getWeekRange();
        this.from = this._formatDate(range.start);
        this.to = this._formatDate(range.end);
        this.activePeriod = 'week';
      }
    }

    this._suppressPush = true;
    this.offset = 0;
    this.fetchItems();
  },

  _buildFilterQueryString: function () {
    var params = new URLSearchParams();
    if (this.activePeriod === 'custom') {
      if (this.from) params.set('from', this.from);
      if (this.to) params.set('to', this.to);
    } else if (this.activePeriod) {
      params.set('period', this.activePeriod);
    }
    this.statusOn.forEach(function (s) { params.append('status', s); });
    this.locationOn.forEach(function (loc) { params.append('pickup_location', loc); });
    if (this.showAll) params.set('show_all', 'true');
    if (this.actionFilter) params.set('filter', this.actionFilter);
    if (this.sort.key && this.sort.key !== 'pickup_date') params.set('sort', this.sort.key);
    if (this.sort.key && this.sort.key !== 'pickup_date') params.set('dir', this.sort.order);
    return params.toString();
  },

  // ═══════════════════════════════════════════════════════════════
  // DATUM-HELPERS
  // ═══════════════════════════════════════════════════════════════

  _formatDate: function (d) {
    return d.toISOString().split('T')[0];
  },

  _getWeekRange: function () {
    // Deze week: vandaag t/m komende zondag (zondag van DEZE week, niet de
    // volgende). Alleen nog-te-doen, netjes binnen deze week.
    var today = new Date();
    var day = today.getDay(); // 0=zo, 1=ma, ..., 6=za
    var daysToSunday = day === 0 ? 0 : (7 - day);
    var endSunday = new Date(today);
    endSunday.setDate(today.getDate() + daysToSunday);
    return { start: new Date(today), end: endSunday };
  },

  _getMonthRange: function () {
    // Deze maand: hele kalendermaand (1e t/m laatste dag van deze maand).
    // 12:00-anker: _formatDate gebruikt toISOString (UTC); op lokale
    // middernacht zou de datum een dag terugschuiven. Met de middag-anker
    // blijft de kalenderdatum kloppen ongeacht de tijdzone.
    var today = new Date();
    var start = new Date(today.getFullYear(), today.getMonth(), 1, 12, 0, 0);
    var end = new Date(today.getFullYear(), today.getMonth() + 1, 0, 12, 0, 0);
    return { start: start, end: end };
  },

  _detectPeriod: function () {
    var today = this._formatDate(new Date());
    var week = this._getWeekRange();
    var weekStart = this._formatDate(week.start);
    var weekEnd = this._formatDate(week.end);
    var month = this._getMonthRange();
    var monthStart = this._formatDate(month.start);
    var monthEnd = this._formatDate(month.end);

    if (this.from === today && this.to === today) return 'today';
    if (this.from === weekStart && this.to === weekEnd) return 'week';
    if (this.from === monthStart && this.to === monthEnd) return 'month';
    if (!this.from && !this.to) return 'all';
    return null;
  }
};
