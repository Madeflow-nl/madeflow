/**
 * List Controller Factory — shared foundation for list pages
 *
 * Provides: tabs, search (debounce 300ms), sort, pagination (load more),
 * QuickView (open/close/nav/keyboard), kebab menu, action sheet.
 *
 * Usage: per-page controllers call createListController(config) and spread
 * the result into their Alpine.data registration.
 *
 *   Alpine.data('customerList', () => ({
 *       ...createListController({ apiUrl: '/api/customers/', ... }),
 *       // page-specific methods here
 *   }))
 */
// eslint-disable-next-line no-unused-vars
function createListController(config) {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    return {
        // === STATE ===
        items: [],
        counts: {},
        loading: false,
        activeTab: config.tabs[0].key,
        search: '',
        sort: { key: config.defaultSort.key, order: config.defaultSort.order },
        offset: 0,
        totalCount: 0,
        hasMore: false,

        // QuickView state
        qvOpen: false,
        qvIndex: -1,
        qvData: null,
        qvLoading: false,

        // Kebab state
        openMenuId: null,

        // Search state
        isSearching: false,
        _searchTimeout: null,

        // Sort popover
        sortPopoverOpen: false,

        // Action sheet (mobile)
        actionSheetOpen: false,
        actionSheetItem: null,

        // === INIT ===
        init: function () {
            if (config.onInit) config.onInit.call(this);
            this.fetchItems();

            // Close kebab menu and action sheet on scroll
            var self = this;
            var tableCard = this.$el.querySelector('.table-card');
            if (tableCard) {
                tableCard.addEventListener('scroll', function () {
                    if (self.openMenuId) self.closeMenus();
                    if (self.actionSheetOpen) self.closeActionSheet();
                });
            }
            window.addEventListener('scroll', function () {
                if (self.openMenuId) self.closeMenus();
            });

            // Close kebab menu on click outside
            document.addEventListener('click', function (e) {
                if (self.openMenuId && !e.target.closest('.action-menu, .kebab-btn')) {
                    self.closeMenus();
                }
            });
        },

        // === DATA FETCHING ===
        fetchItems: function (append) {
            var self = this;
            this.loading = true;

            var params = new URLSearchParams();
            var tabDef = config.tabs.find(function (t) { return t.key === self.activeTab; });
            if (tabDef && tabDef.param) params.set('tab', tabDef.param);
            if (this.search) params.set('search', this.search);
            params.set('sort', this.sort.key);
            params.set('order', this.sort.order);
            params.set('limit', config.pageSize);
            params.set('offset', this.offset);

            fetch(config.apiUrl + '?' + params.toString(), {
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
                    }
                    self.counts = data.counts || {};
                    self.totalCount = data.total || 0;
                    self.hasMore = self.items.length < self.totalCount;
                    if (config.onFetchSuccess) config.onFetchSuccess.call(self, data);
                })
                .catch(function (err) {
                    if (typeof showToast === 'function') {
                        showToast('error', gettext('Kon gegevens niet laden'));
                    }
                    console.error('List fetch error:', err);
                })
                .finally(function () {
                    self.loading = false;
                });
        },

        // === TABS ===
        switchTab: function (key) {
            this.activeTab = key;
            this.offset = 0;
            this.search = '';
            this.isSearching = false;
            this.closeQuickView();
            this.fetchItems();
        },

        tabCount: function (key) {
            var c = this.counts[key];
            return c != null ? c : '';
        },

        // === SEARCH ===
        toggleSearch: function () {
            this.isSearching = !this.isSearching;
            if (!this.isSearching) {
                this.search = '';
                this.offset = 0;
                this.fetchItems();
            }
        },

        onSearchInput: function () {
            var self = this;
            clearTimeout(this._searchTimeout);
            this._searchTimeout = setTimeout(function () {
                self.offset = 0;
                self.fetchItems();
            }, 300);
        },

        onSearchBlur: function () {
            if (!this.search) {
                this.isSearching = false;
            }
        },

        // === SORT ===
        toggleSortPopover: function () {
            this.sortPopoverOpen = !this.sortPopoverOpen;
        },

        pickSort: function (key) {
            if (this.sort.key === key) {
                this.sort.order = this.sort.order === 'asc' ? 'desc' : 'asc';
            } else {
                this.sort.key = key;
                this.sort.order = 'asc';
            }
            this.sortPopoverOpen = false;
            this.offset = 0;
            this.fetchItems();
        },

        sortColumn: function (key) {
            this.pickSort(key);
        },

        isSorted: function (key) {
            return this.sort.key === key;
        },

        sortDir: function (key) {
            return this.sort.key === key ? this.sort.order : null;
        },

        // === PAGINATION ===
        loadMore: function () {
            this.offset = this.items.length;
            this.fetchItems(true);
        },

        // === QUICKVIEW ===
        openQuickView: function (index) {
            this.qvIndex = index;
            this.qvOpen = true;
            this.qvData = null;
            if (config.quickViewUrl) {
                this.fetchQuickViewData();
            } else {
                this.qvData = this.items[index];
            }
        },

        closeQuickView: function () {
            this.qvOpen = false;
            this.qvIndex = -1;
            this.qvData = null;
        },

        fetchQuickViewData: function () {
            if (this.qvIndex < 0 || this.qvIndex >= this.items.length) return;
            var self = this;
            this.qvLoading = true;

            var item = this.items[this.qvIndex];
            var url = config.quickViewUrl.replace('{id}', item.id);

            fetch(url, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (resp) {
                    if (!resp.ok) throw new Error('Detail laden mislukt');
                    return resp.json();
                })
                .then(function (data) {
                    self.qvData = data;
                })
                .catch(function () {
                    if (typeof showToast === 'function') {
                        showToast('error', gettext('Detail kon niet geladen worden'));
                    }
                })
                .finally(function () {
                    self.qvLoading = false;
                });
        },

        qvNav: function (dir) {
            var newIndex = this.qvIndex + dir;
            if (newIndex >= 0 && newIndex < this.items.length) {
                this.qvIndex = newIndex;
                this.qvData = null;
                if (config.quickViewUrl) {
                    this.fetchQuickViewData();
                } else {
                    this.qvData = this.items[newIndex];
                }
            }
        },

        qvHasPrev: function () { return this.qvIndex > 0; },
        qvHasNext: function () { return this.qvIndex < this.items.length - 1; },
        qvCounter: function () { return (this.qvIndex + 1) + ' van ' + this.items.length; },

        handleKeydown: function (e) {
            if (!this.qvOpen) return;
            if (e.key === 'Escape') this.closeQuickView();
            if (e.key === 'j' || e.key === 'ArrowRight') this.qvNav(1);
            if (e.key === 'k' || e.key === 'ArrowLeft') this.qvNav(-1);
        },

        // === KEBAB MENU ===
        toggleMenu: function (id) {
            this.openMenuId = this.openMenuId === id ? null : id;
        },

        closeMenus: function () {
            this.openMenuId = null;
        },

        // === ACTION SHEET (mobile) ===
        openActionSheet: function (index) {
            this.actionSheetItem = this.items[index];
            this.actionSheetOpen = true;
        },

        closeActionSheet: function () {
            this.actionSheetOpen = false;
            this.actionSheetItem = null;
        },

        // === HELPERS ===
        itemCountText: function () {
            var shown = this.items.length;
            var total = this.totalCount;
            if (total === 0) return '';
            if (shown >= total) return zin(gettext('%(aantal)s resultaten'), { aantal: total });
            return zin(gettext('%(getoond)s van %(totaal)s'), { getoond: shown, totaal: total });
        }
    };
}
