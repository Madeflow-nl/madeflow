/**
 * Accounts List Controller — Alpine.js component
 *
 * Built on createListController() from list-controller.js.
 * Manages the account list page: tab filtering (all/active/inactive),
 * search, sort, date range filter, pagination, QuickView, and kebab menu.
 *
 * Usage: <div x-data="accountList"> ... </div>
 */
document.addEventListener('alpine:init', function () {
    Alpine.data('accountList', function () {
        return Object.assign({}, createListController({
            apiUrl: '/klanten/accounts/api/list/',
            tabs: [
                { key: 'all', label: 'Alles', param: null },
                { key: 'active', label: 'Actief', param: 'active' },
                { key: 'inactive', label: 'Inactief', param: 'inactive' }
            ],
            defaultSort: { key: 'customer_name', order: 'asc' },
            sortOptions: [
                { key: 'customer_name', label: 'Naam' },
                { key: 'price_category', label: 'Prijscategorie' },
                { key: 'last_order_date', label: 'Laatste bestelling' },
                { key: 'outstanding_amount', label: 'Openstaand' }
            ],
            pageSize: 50,
            quickViewUrl: '/klanten/accounts/api/{id}/detail/',
            onInit: function () {
                var self = this;
                loadWeetje().then(function (w) { self.weetje = w; });
            }
        }), {
            // === Account-specific state ===
            weetje: null,
            // === Override fetchItems to inject date params ===
            fetchItems: function (append) {
                var self = this;
                this.loading = true;

                var params = new URLSearchParams();

                // Tab param
                var tabs = [
                    { key: 'all', param: null },
                    { key: 'active', param: 'active' },
                    { key: 'inactive', param: 'inactive' }
                ];
                var tabDef = tabs.find(function (t) { return t.key === self.activeTab; });
                if (tabDef && tabDef.param) params.set('tab', tabDef.param);

                if (this.search) params.set('search', this.search);
                params.set('sort', this.sort.key);
                params.set('order', this.sort.order);
                params.set('limit', '50');
                params.set('offset', String(this.offset));

                fetch('/klanten/accounts/api/list/?' + params.toString(), {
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
                    })
                    .catch(function () {
                        if (typeof showToast === 'function') {
                            showToast('error', 'Kon gegevens niet laden');
                        }
                    })
                    .finally(function () {
                        self.loading = false;
                    });
            },

            // === Toggle active/inactive via AJAX POST ===
            toggleAccount: function (id) {
                var self = this;
                fetch('/klanten/accounts/' + id + '/toggle/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin'
                })
                    .then(function (resp) {
                        if (!resp.ok) throw new Error('Toggle mislukt');
                        self.closeMenus();
                        self.closeActionSheet();
                        if (self.qvOpen) self.closeQuickView();
                        self.offset = 0;
                        self.fetchItems();
                        showToast('success', 'Account bijgewerkt');
                    })
                    .catch(function () {
                        showToast('error', 'Kon account niet bijwerken');
                    });
            },

            // === Formatting helpers ===
            formatOutstanding: function (value) {
                if (!value || value === '0.00') return '\u2014';
                // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
                return window.BoBedrag.bedrag(parseFloat(value));
            },

            formatLastOrder: function (dateStr) {
                if (!dateStr) return '\u2014';
                var now = new Date();
                var d = new Date(dateStr + 'T00:00:00');
                var diff = Math.floor((now - d) / 86400000);
                if (diff === 0) return 'vandaag';
                if (diff === 1) return 'gisteren';
                if (diff < 30) return diff + ' dagen geleden';
                return d.toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' });
            },

            // === CSRF token ===
            _csrfToken: function () {
                var el = document.querySelector('[name=csrfmiddlewaretoken]');
                if (el) return el.value;
                var match = document.cookie.match(/csrftoken=([^;]+)/);
                return match ? match[1] : '';
            }
        });
    });
});
