/**
 * MadeFlow Dashboard Controller — Alpine.js component
 *
 * Handles section toggle, remark filter, tile deeplink, bulk selection,
 * sort headers, QuickView integration, kebab menus, and action sheets.
 *
 * Each section has independent filter/sort state.
 *
 * Usage: <div x-data="dashboardController"> ... </div>
 */
document.addEventListener('alpine:init', function () {
  Alpine.data('dashboardController', function () {
    return {
      // Section open/closed state keyed by element id
      openSections: {},

      // Remark filter (only section-new for now)
      remarkFilterActive: false,

      // Checkbox selection per section: { 'section-new': Set([1,2]), ... }
      selectedOrders: {},

      // Loading state per section (during AJAX sort)
      loading: {},

      // Kebab menu: which order's kebab is open (null = none)
      activeKebab: null,

      // Action sheet (mobile): which order is shown (null = none)
      actionSheetOrder: null,

      // Action sheet for section "Actie vereist" (separate state to avoid conflicts)
      actionSheetActionOrder: null,
      actionSheetActionBadge: null,

      // Per-section filter/sort state
      sections: {
        new: { filter: '', opm: false, sort: '' },
        action: { filter: 'all', opm: false, sort: 'pickup' },
        contact: { filter: 'unread', sort: '-date' },
      },

      // Endpoint URLs (read from data attributes)
      _urls: {},

      // Last visit timestamp (ISO string, from server)
      lastVisitAt: '',

      init: function () {
        var self = this;
        document.querySelectorAll('.sub-inbox').forEach(function (el) {
          self.openSections[el.id] = el.classList.contains('open');
          self.selectedOrders[el.id] = new Set();
          self.loading[el.id] = false;
        });
        // Close kebab menus on click outside
        document.addEventListener('click', function () {
          self.activeKebab = null;
        });

        // Read endpoint URLs from data attributes
        var root = self.$el;
        self._urls = {
          'section-new': root.dataset.urlNewOrders || '',
          'section-action': root.dataset.urlActionRequired || '',
          'section-msg': root.dataset.urlContact || '',
        };
        self.lastVisitAt = root.dataset.lastVisitAt || '';

        // Read initial state from URL params
        var params = new URLSearchParams(window.location.search);
        if (params.has('new_filter')) self.sections.new.filter = params.get('new_filter');
        if (params.get('new_opm') === '1') self.sections.new.opm = true;
        if (params.has('new_sort')) self.sections.new.sort = params.get('new_sort');

        if (params.has('action_filter')) self.sections.action.filter = params.get('action_filter');
        if (params.get('action_opm') === '1') self.sections.action.opm = true;
        if (params.has('action_sort')) self.sections.action.sort = params.get('action_sort');

        if (params.has('contact_filter')) self.sections.contact.filter = params.get('contact_filter');
        if (params.has('contact_sort')) self.sections.contact.sort = params.get('contact_sort');

        // Browser back/forward
        window.addEventListener('popstate', function () {
          var p = new URLSearchParams(window.location.search);
          self.sections.new.filter = p.get('new_filter') || '';
          self.sections.new.opm = p.get('new_opm') === '1';
          self.sections.new.sort = p.get('new_sort') || '';

          self.sections.action.filter = p.get('action_filter') || 'all';
          self.sections.action.opm = p.get('action_opm') === '1';
          self.sections.action.sort = p.get('action_sort') || 'pickup';

          self.sections.contact.filter = p.get('contact_filter') || 'unread';
          self.sections.contact.sort = p.get('contact_sort') || '-date';

          self.fetchAll();
        });
      },

      // ── Section toggle ────────────────────────────────────────
      toggleSection: function (sectionId) {
        this.openSections[sectionId] = !this.openSections[sectionId];
      },

      openSection: function (sectionId) {
        this.openSections[sectionId] = true;
        this.$nextTick(function () {
          var el = document.getElementById(sectionId);
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        });
      },

      // ── Remark filter ─────────────────────────────────────────
      toggleRemarkFilter: function () {
        this.remarkFilterActive = !this.remarkFilterActive;
        // Clear selection when filter changes (hidden items should not stay selected)
        this.selectedOrders['section-new'] = new Set();
      },

      isItemVisible: function (hasRemark) {
        return !this.remarkFilterActive || hasRemark;
      },

      // ── Checkbox / bulk selection ─────────────────────────────
      toggleSelectAll: function (sectionId, checked) {
        var set = new Set();
        if (checked) {
          var self = this;
          var section = document.getElementById(sectionId);
          if (section) {
            section.querySelectorAll('[data-order-id]').forEach(function (item) {
              var hasRemark = item.classList.contains('has-remark');
              if (!self.remarkFilterActive || hasRemark) {
                var id = parseInt(item.dataset.orderId, 10);
                if (id) set.add(id);
              }
            });
          }
        }
        this.selectedOrders[sectionId] = set;
      },

      toggleOrderSelection: function (sectionId, orderId) {
        var set = this.selectedOrders[sectionId] || new Set();
        if (set.has(orderId)) {
          set.delete(orderId);
        } else {
          set.add(orderId);
        }
        // Create new Set to trigger Alpine reactivity
        this.selectedOrders[sectionId] = new Set(set);
      },

      isOrderSelected: function (sectionId, orderId) {
        return this.selectedOrders[sectionId]
          ? this.selectedOrders[sectionId].has(orderId)
          : false;
      },

      selectedCount: function (sectionId) {
        return this.selectedOrders[sectionId]
          ? this.selectedOrders[sectionId].size
          : 0;
      },

      isAllSelected: function (sectionId) {
        var section = document.getElementById(sectionId);
        if (!section) return false;
        var self = this;
        var visible = [];
        section.querySelectorAll('[data-order-id]').forEach(function (item) {
          var hasRemark = item.classList.contains('has-remark');
          if (!self.remarkFilterActive || hasRemark) {
            visible.push(parseInt(item.dataset.orderId, 10));
          }
        });
        if (visible.length === 0) return false;
        var set = self.selectedOrders[sectionId];
        if (!set || set.size === 0) return false;
        return visible.every(function (id) { return set.has(id); });
      },

      isSomeSelected: function (sectionId) {
        var count = this.selectedCount(sectionId);
        return count > 0 && !this.isAllSelected(sectionId);
      },

      // ── Per-section filter/sort methods ──────────────────────
      setFilter: function (section, value) {
        var state = this.sections[section];
        if (!state) return;
        state.filter = state.filter === value ? '' : value;
        this._fetchBySection(section);
        this.updateUrl();
      },

      setSort: function (section, value) {
        var state = this.sections[section];
        if (!state) return;
        if (state.sort === value) {
          state.sort = '-' + value;
        } else if (state.sort === '-' + value) {
          state.sort = '';
        } else {
          state.sort = value;
        }
        this._fetchBySection(section);
        this.updateUrl();
      },

      toggleOpm: function (section) {
        var state = this.sections[section];
        if (!state || state.opm === undefined) return;
        state.opm = !state.opm;
        this._fetchBySection(section);
        this.updateUrl();
      },

      // Map section name → sectionId
      _sectionIdMap: {
        new: 'section-new',
        action: 'section-action',
        contact: 'section-msg',
      },

      _fetchBySection: function (section) {
        var sectionId = this._sectionIdMap[section];
        if (sectionId) this.fetchSection(sectionId);
      },

      // ── AJAX fetch ─────────────────────────────────────────────
      fetchSection: function (sectionId) {
        var self = this;
        var baseUrl = self._urls[sectionId];
        if (!baseUrl) return;

        var refMap = {
          'section-new': 'sectionNewBody',
          'section-action': 'sectionActionBody',
          'section-msg': 'sectionContactBody',
        };
        var refName = refMap[sectionId];
        var container = self.$refs[refName];
        if (!container) return;

        // Build query string based on section-specific state
        var params = new URLSearchParams();

        if (sectionId === 'section-new') {
          var ns = self.sections.new;
          if (ns.filter) params.set('period', ns.filter);
          if (ns.opm) params.set('opm', '1');
          if (ns.sort) params.set('sort', ns.sort);
          if (ns.filter === 'last_visit' && self.lastVisitAt) {
            params.set('last_visit', self.lastVisitAt);
          }
        } else if (sectionId === 'section-action') {
          var as = self.sections.action;
          if (as.filter) params.set('type', as.filter);
          if (as.opm) params.set('opm', '1');
          if (as.sort) params.set('sort', as.sort);
        } else if (sectionId === 'section-msg') {
          var cs = self.sections.contact;
          if (cs.filter) params.set('status', cs.filter);
          if (cs.sort) params.set('sort', cs.sort);
        }

        var url = baseUrl + (params.toString() ? '?' + params.toString() : '');

        self.loading[sectionId] = true;
        container.classList.add('is-loading');

        fetch(url, {
          method: 'GET',
          headers: { 'X-Requested-With': 'XMLHttpRequest' },
          credentials: 'same-origin',
        })
          .then(function (response) {
            if (!response.ok) throw new Error('Response not ok: ' + response.status);
            return response.text();
          })
          .then(function (html) {
            container.innerHTML = html;
            Alpine.initTree(container);
            self.selectedOrders[sectionId] = new Set();

            // Update count badge from data-count attribute
            var countEl = container.querySelector('[data-count]');
            if (countEl) {
              var count = parseInt(countEl.dataset.count, 10) || 0;
              var badge = document.querySelector('#' + sectionId + ' .sub-inbox-count');
              if (badge) badge.textContent = count;
            }
          })
          .catch(function (error) {
            console.error('[dashboard] fetch error:', error);
          })
          .finally(function () {
            self.loading[sectionId] = false;
            container.classList.remove('is-loading');
          });
      },

      fetchAll: function () {
        this.fetchSection('section-new');
        this.fetchSection('section-action');
        this.fetchSection('section-msg');
      },

      updateUrl: function () {
        var params = new URLSearchParams();
        var ns = this.sections.new;
        var as = this.sections.action;
        var cs = this.sections.contact;

        if (ns.filter) params.set('new_filter', ns.filter);
        if (ns.opm) params.set('new_opm', '1');
        if (ns.sort) params.set('new_sort', ns.sort);

        if (as.filter && as.filter !== 'all') params.set('action_filter', as.filter);
        if (as.opm) params.set('action_opm', '1');
        if (as.sort && as.sort !== 'pickup') params.set('action_sort', as.sort);

        if (cs.filter && cs.filter !== 'unread') params.set('contact_filter', cs.filter);
        if (cs.sort && cs.sort !== '-date') params.set('contact_sort', cs.sort);

        var qs = params.toString();
        var newUrl = qs
          ? window.location.pathname + '?' + qs
          : window.location.pathname;
        if (window.location.search !== (qs ? '?' + qs : '')) {
          history.pushState({ filters: true }, '', newUrl);
        }
      },

      // ── Sort (AJAX, legacy — uses section-aware state) ────
      sortSection: function (sectionName, column) {
        this.setSort(sectionName, column);
      },

      _nextSortDir: function (sectionName, column) {
        // Read current sort state from the DOM (server-rendered sort classes)
        var sectionId = 'section-' + sectionName;
        var section = document.getElementById(sectionId);
        if (!section) return 'asc';

        var header = section.querySelector('[data-sort="' + column + '"]');
        if (!header) return 'asc';

        // Uses is-sorted / sort-asc classes (matches order list pattern)
        if (header.classList.contains('is-sorted')) {
          return header.classList.contains('sort-asc') ? 'desc' : 'asc';
        }
        return 'asc';
      },

      // ── QuickView ─────────────────────────────────────────────
      openQuickView: function (orderId, sectionId) {
        var ids = this.getOrderIdsInSection(sectionId);
        if (window.quickview) {
          window.quickview.open(parseInt(orderId, 10), ids);
        }
      },

      getOrderIdsInSection: function (sectionId) {
        var section = document.getElementById(sectionId);
        if (!section) return [];
        var rows = section.querySelectorAll('[data-order-id]');
        return Array.prototype.map.call(rows, function (row) {
          return parseInt(row.dataset.orderId, 10);
        });
      },

      // ── Kebab menu (desktop) ──────────────────────────────────
      toggleKebab: function (orderId) {
        this.activeKebab = this.activeKebab === orderId ? null : orderId;
      },

      closeAllKebabs: function () {
        this.activeKebab = null;
      },

      // ── Action sheet (mobile) ─────────────────────────────────
      openActionSheet: function (orderId) {
        this.actionSheetOrder = orderId;
      },

      closeActionSheet: function () {
        this.actionSheetOrder = null;
      },

      // ── Kebab actions ─────────────────────────────────────────
      markAsSeen: function (orderId) {
        this.closeAllKebabs();
        if (!orderId) return;
        fetch('/orders/' + orderId + '/update-status/', {
          method: 'POST',
          headers: {
            'X-Requested-With': 'XMLHttpRequest',
            'X-CSRFToken': document.querySelector('[name=csrfmiddlewaretoken]')
              ? document.querySelector('[name=csrfmiddlewaretoken]').value
              : document.cookie.replace(/(?:(?:^|.*;\s*)csrftoken\s*=\s*([^;]*).*$)|^.*$/, '$1'),
            'Content-Type': 'application/json',
          },
          credentials: 'same-origin',
          body: JSON.stringify({ status: 'seen' }),
        })
          .then(function (response) {
            if (!response.ok) throw new Error('Response not ok: ' + response.status);
            // Remove the row from the DOM
            document.querySelectorAll('[data-order-id="' + orderId + '"]').forEach(function (el) {
              el.remove();
            });
          })
          .catch(function (error) {
            console.error('[dashboard] markAsSeen error:', error);
          });
      },

      printPakbon: function (orderId) {
        this.closeAllKebabs();
        if (orderId) window.open('/orders/' + orderId + '/packing-slip/', '_blank');
      },

      openDetail: function (orderId) {
        this.closeAllKebabs();
        if (orderId) window.location.href = '/orders/' + orderId + '/';
      },

      // ── Bulk bar actions ───────────────────────────────────────
      clearAllSelections: function () {
        var self = this;
        Object.keys(this.selectedOrders).forEach(function (key) {
          self.selectedOrders[key] = new Set();
        });
      },

      bulkMarkAsSeen: function () {
        var self = this;
        var ids = Array.from(this.selectedOrders['section-new'] || []);
        if (ids.length === 0) return;
        ids.forEach(function (id) {
          self.markAsSeen(id);
        });
        this.selectedOrders['section-new'] = new Set();
      },

      bulkPrintPakbonnen: function () {
        var ids = [];
        var self = this;
        Object.keys(this.selectedOrders).forEach(function (key) {
          var set = self.selectedOrders[key];
          if (set) {
            set.forEach(function (id) { ids.push(id); });
          }
        });
        if (ids.length === 0) return;
        ids.forEach(function (id) {
          window.open('/orders/' + id + '/packing-slip/', '_blank');
        });
      },

      // ── Action sheet for "Actie vereist" section (mobile) ─────
      openActionSheetAction: function (orderId, badgeText) {
        this.actionSheetActionOrder = orderId;
        this.actionSheetActionBadge = badgeText;
      },

      closeActionSheetAction: function () {
        this.actionSheetActionOrder = null;
        this.actionSheetActionBadge = null;
      },

      // ── Context-dependent kebab actions (Actie vereist) ───────
      // TODO: planDatum — replace with planning modal or dedicated URL when available
      planDatum: function (orderId) {
        this.closeAllKebabs();
        if (orderId) window.location.href = '/orders/' + orderId + '/';
      },

      // TODO: stuurBetaallink — replace with AJAX call to send payment link when available
      stuurBetaallink: function (orderId) {
        this.closeAllKebabs();
        if (orderId) window.location.href = '/orders/' + orderId + '/';
      },

      // TODO: markeerBetaald — replace with AJAX call to mark invoice as paid when available
      markeerBetaald: function (orderId) {
        this.closeAllKebabs();
        if (orderId) window.location.href = '/orders/' + orderId + '/';
      },
    };
  });
});
