/**
 * Orders List Controller — Alpine.js component
 *
 * Built on createListController() from list-controller.js.
 * Manages the Orders list page: period/status/location filters,
 * sort, search, checkbox selection, bulk actions via /orders/api/bulk-status/,
 * batch packing slips, QuickView, and browser history.
 *
 * Opgesplitst (ADR-0007): de filter/periode/datum/URL-logica staat in
 * orders-list-filters.js (window.ordersListFilters) en de selectie/bulk-acties
 * in orders-list-selection.js (window.ordersListSelection); beide worden hier via
 * Object.assign ingemengd en draaien met deze controller als `this`. Laad-volgorde
 * staat in order_list.html (modules vóór dit bestand).
 *
 * Usage: <div x-data="ordersListController"> ... </div>
 */
document.addEventListener('alpine:init', function () {
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
  var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
  Alpine.data('ordersListController', function () {
    return Object.assign({}, createListController({
      apiUrl: '/orders/api/list/',
      tabs: [
        { key: 'all', label: gettext('Alles'), param: null }
      ],
      defaultSort: { key: 'pickup_date', order: 'desc' },
      pageSize: 200,
      onInit: function () {
        var self = this;
        loadWeetje().then(function (w) { self.weetje = w; });

        // Read initial state from URL params
        var params = new URLSearchParams(window.location.search);
        this.from = params.get('from') || '';
        this.to = params.get('to') || '';
        // Paneel status/locatie = enige bron, gezaaid uit de URL (multi-value).
        // Locatie wordt op id gefilterd (server-side), dus de URL draagt ids.
        this.statusOn = params.getAll('status');
        this.locationOn = params.getAll('pickup_location');
        this.showAll = params.get('show_all') === 'true';
        // Tab Post (/orders/post/) start op het filter per post.
        this.startFilter = this.$el.dataset.startFilter || '';
        this.lijstUrl = this.$el.dataset.lijstUrl || '/orders/';
        this.actionFilter = params.get('filter') || this.startFilter;
        if (this.luisterNaarVerzend) this.luisterNaarVerzend();
        // ?uitgelicht=<ordernummer>: die ene bestelling zoeken en met een gouden rand tonen
        // (de demo-webshop linkt hierheen na een proefbestelling).
        this.uitgelicht = params.get('uitgelicht') || '';
        if (this.uitgelicht) this.search = this.uitgelicht;

        // Override sort from URL if present
        if (params.get('sort')) this.sort.key = params.get('sort');
        if (params.get('dir')) this.sort.order = params.get('dir');

        // Determine active period from URL
        var period = params.get('period');
        if (this.actionFilter === 'action_required' || this.actionFilter === 'cod_ready_overdue' || this.actionFilter === 'per_post') {
          this.from = '';
          this.to = '';
          this.showAll = true;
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
        } else if (period === 'month') {
          var range = this._getMonthRange();
          this.from = this._formatDate(range.start);
          this.to = this._formatDate(range.end);
          this.activePeriod = 'month';
        } else if (this.from || this.to) {
          // Custom dates from URL (from/to without preset period)
          this.activePeriod = 'custom';
          this.customFrom = this.from;
          this.customTo = this.to;
          this.showCustomDates = true;
        } else {
          // Default or explicit ?period=week
          var range = this._getWeekRange();
          this.from = this._formatDate(range.start);
          this.to = this._formatDate(range.end);
          this.activePeriod = 'week';
        }

        // Keyboard listeners
        document.addEventListener('keydown', function (e) {
          if (e.key === 'Escape') {
            // QuickView handled by base controller
          }
        });

        // Browser back/forward
        window.addEventListener('popstate', function () {
          self._onPopState();
        });
      },
      onFetchSuccess: function () {
        if (this._suppressPush) {
          this._suppressPush = false;
          return;
        }
        var qs = this._buildFilterQueryString();
        var newUrl = qs
          ? window.location.pathname + '?' + qs
          : window.location.pathname;
        if (window.location.search !== (qs ? '?' + qs : '')) {
          history.pushState({ filters: true }, '', newUrl);
        }
      }
    }), window.ordersListFilters, window.ordersListSelection, window.ordersListVerzenden, {
      // ═══════════════════════════════════════════════════════════════
      // ORDER-SPECIFIC STATE
      // ═══════════════════════════════════════════════════════════════

      weetje: null,

      // Period / filter state
      from: '',
      to: '',
      showAll: false,
      activePeriod: null,
      showCustomDates: false,
      customFrom: '',
      customTo: '',
      actionFilter: '',
      startFilter: '',
      lijstUrl: '/orders/',

      // Selection state
      selectedIds: [],
      bulkLoading: false,
      // Niet-betaalde bestellingen die bij 'Voltooien' eerst een afrekenkeuze nodig hebben.
      settleRows: [],
      settleOptions: [],

      // Kebab: id van de rij met een open ⋯-menu (één tegelijk; null = dicht)
      openMenuId: null,

      // Filterpaneel (COMMIT_4, Optie A): status + locatie zijn server-side
      // multi-select; sorteren blijft server-side.
      filterPanelOpen: false,
      statusOn: [],
      locationOn: [],

      // Sorteer-opties voor het filterpaneel (component-property zodat de
      // template-x-for ze ziet; de base-controller leest deze niet).
      sortOptions: [
        { key: 'pickup_date', label: gettext('Datum') },
        { key: 'customer_name', label: gettext('Klant') },
        { key: 'status', label: gettext('Status') }
      ],

      // pushState suppression flag
      _suppressPush: false,

      // ═══════════════════════════════════════════════════════════════
      // OVERRIDE: fetchItems — inject extra filter params
      // ═══════════════════════════════════════════════════════════════

      fetchItems: function (append) {
        var self = this;
        this.loading = true;

        var params = new URLSearchParams();

        // Search
        if (this.search) params.set('search', this.search);

        // Sort
        params.set('sort', this.sort.key);
        params.set('order', this.sort.order);
        params.set('dir', this.sort.order);

        // Pagination
        params.set('limit', '200');
        params.set('offset', this.offset);

        // Markeer getoonde orders als gezien (alleen vanuit de bestellingen-lijst;
        // de dot/accent verschijnt eenmalig voor een nieuwe order en is daarna weg).
        params.set('mark_seen', '1');

        // Order-specific filters
        // Zoeken kijkt altijd door alle periodes (productowner, 29 nov 2026): tijdens het
        // zoeken geen datums meesturen. De server past dezelfde regel toe.
        if (!this.search) {
          if (this.from) params.set('from', this.from);
          if (this.to) params.set('to', this.to);
          if (this.activePeriod === 'all') params.set('period', 'all');
        }
        // Paneel-filters server-side: elke status/locatie als herhaalde param
        // (status=a&status=b). De server leest ze via getlist + allowlist.
        this.statusOn.forEach(function (s) { params.append('status', s); });
        this.locationOn.forEach(function (loc) { params.append('pickup_location', loc); });
        if (this.showAll) params.set('show_all', 'true');
        if (this.actionFilter) params.set('filter', this.actionFilter);

        fetch('/orders/api/list/?' + params.toString(), {
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'same-origin'
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Laden mislukt');
            return resp.json();
          })
          .then(function (data) {
            if (append) {
              self.items = self.items.concat(data.items);
            } else {
              self.items = data.items;
              self.selectedIds = [];
            }
            self.counts = data.counts || {};
            if (self.startPolling) self.startPolling();
            self.totalCount = data.total || 0;
            self.hasMore = self.items.length < self.totalCount;

            if (self._suppressPush) {
              self._suppressPush = false;
            } else {
              var qs = self._buildFilterQueryString();
              var newUrl = qs
                ? window.location.pathname + '?' + qs
                : window.location.pathname;
              if (window.location.search !== (qs ? '?' + qs : '')) {
                history.pushState({ filters: true }, '', newUrl);
              }
            }
          })
          .catch(function (err) {
            if (typeof showToast === 'function') {
              showToast('error', gettext('Fout bij laden van orders.'));
            }
            console.error('List fetch error:', err);
          })
          .finally(function () {
            self.loading = false;
          });
      },

      // ═══════════════════════════════════════════════════════════════
      // COMPUTED LABELS
      // ═══════════════════════════════════════════════════════════════

      totalCountLabel: function () {
        return zin(gettext('%(aantal)s totaal'), { aantal: this.totalCount });
      },

      loadedCountLabel: function () {
        return zin(gettext('%(geladen)s van %(totaal)s geladen'), { geladen: this.items ? this.items.length : 0, totaal: this.totalCount });
      },

      selectedCount: function () {
        return this.selectedIds ? this.selectedIds.length : 0;
      },

      selectedReadyShippingCount: function () {
        if (!this.selectedIds || !this.items) return 0;
        var ids = this.selectedIds;
        return this.items.filter(function (item) {
          // Post: "onderweg" is niet afgerond; dat volgt uit de scan of Voltooien.
          return item.status === 'ready_shipping' && !item.is_post && ids.indexOf(item.id) !== -1;
        }).length;
      },

      selectedCompletableCount: function () {
        if (!this.selectedIds || !this.items) return 0;
        var ids = this.selectedIds;
        return this.items.filter(function (item) {
          return (item.status === 'processing' || item.status === 'ready_pickup' || item.status === 'ready_shipping')
            && ids.indexOf(item.id) !== -1;
        }).length;
      },

      // Bevat de selectie een terminale rij (cancelled/refunded/completed)?
      // Zo ja: Klaar melden + Voltooien gaan uit (buitendeur, T8); de
      // transition-guard in bulk_status_api blijft het vangnet.
      selectedHasTerminal: function () {
        if (!this.selectedIds || !this.items) return false;
        var ids = this.selectedIds;
        return this.items.some(function (item) {
          return ids.indexOf(item.id) !== -1
            && (item.status === 'cancelled' || item.status === 'refunded' || item.status === 'completed');
        });
      },

      // ═══════════════════════════════════════════════════════════════
      // DAG-GROEPERING (client-side; API levert items al gesorteerd)
      // ═══════════════════════════════════════════════════════════════

      // Groepeer this.items op pickup_date (ISO) tot dag-blokken, met behoud
      // van de oorspronkelijke platte index per rij (openQuickView verwacht de
      // positie in this.items). Bestellingen zonder datum -> "Zonder datum",
      // altijd achteraan. Label komt uit het server-geformatteerde
      // pickup_date_display (geen JS-datumcode; Safari-14-veilig).
      dayGroups: function () {
        var items = this.items || [];
        var todayIso = this._formatDate(new Date());
        var groups = [];
        var byKey = {};
        // De server levert al de gefilterde set; geen client-side filter meer.
        // index blijft de positie in this.items (forEach-index) zodat
        // openQuickView klopt.
        items.forEach(function (item, index) {
          var key = item.pickup_date || 'none';
          if (!byKey[key]) {
            byKey[key] = {
              key: key,
              label: key === 'none' ? gettext('Zonder datum') : (item.pickup_date_display || key),
              isToday: key === todayIso,
              rows: []
            };
            groups.push(byKey[key]);
          }
          byKey[key].rows.push({ item: item, index: index });
        });
        // "Zonder datum" naar het einde, datumgroepen in API-volgorde laten.
        if (byKey.none) {
          groups = groups.filter(function (g) { return g.key !== 'none'; });
          groups.push(byKey.none);
        }
        return groups;
      },

      // ═══════════════════════════════════════════════════════════════
      // ROW CLASSES
      // ═══════════════════════════════════════════════════════════════

      rowClass: function (item) {
        var cls = {};
        // Klaar voor afhaal/verzending = nog actief werk: vol zichtbaar laten.
        // Alleen afgeronde/geannuleerde bestellingen grijs (afgehandeld).
        if (item.status === 'completed' || item.status === 'cancelled') cls['order-row-done'] = true;
        if (this.isSelected(item.id)) cls['order-row-selected'] = true;
        if (!item.is_seen) cls['is-new'] = true;
        if (item.has_notes) cls['has-remark'] = true;
        // ostat in het class-object (niet als string erachter: object+string werd "[object Object] ...").
        cls['ostat--' + this.rijKleur(item)] = true;
        if (this.uitgelicht && item.order_number === this.uitgelicht) cls['order-row-uitgelicht'] = true;
        return cls;
      },

      // ═══════════════════════════════════════════════════════════════
      // QUICKVIEW
      // ═══════════════════════════════════════════════════════════════

      openQuickView: function (index) {
        var item = this.items[index];
        if (!item) return;
        var orderIds = this.items.map(function (i) { return i.id; });
        window.quickview.open(item.id, orderIds);
      },

      // ═══════════════════════════════════════════════════════════════
      // KEBAB-MENU (rij-acties; geen nieuwe business-logica)
      // ═══════════════════════════════════════════════════════════════

      toggleMenu: function (id) {
        this.openMenuId = this.openMenuId === id ? null : id;
      }
    });
  });
});
