/**
 * Customers List Controller — Alpine.js component
 *
 * Built on createListController() from list-controller.js.
 * Manages the customer list page: tab filtering
 * (alle/met-login/op-rekening/gearchiveerd), search, sort, pagination,
 * QuickView, and kebab menu.
 *
 * Usage: <div x-data="customerList"> ... </div>
 */
document.addEventListener('alpine:init', function () {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    const pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    const lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    const locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    Alpine.data('customerList', function () {
        return Object.assign({}, createListController({
            apiUrl: '/customers/api/list/',
            tabs: [
                { key: 'alle', label: 'Alle klanten', param: 'alle' },
                { key: 'met-login', label: 'Met webshop-login', param: 'met-login' },
                { key: 'op-rekening', label: 'Op rekening', param: 'op-rekening' },
                { key: 'gearchiveerd', label: 'Gearchiveerd', param: 'gearchiveerd' }
            ],
            defaultTab: 'alle',
            defaultSort: { key: 'name', order: 'asc' },
            sortOptions: [
                { key: 'name', label: 'Naam' },
                { key: 'company', label: 'Bedrijf' },
                { key: 'price_category', label: 'Categorie' },
                { key: 'email', label: 'Email' },
                { key: 'order_count', label: 'Aantal orders' },
                { key: 'last_order_date', label: 'Laatst besteld' },
                { key: 'total_spent', label: 'Totaal besteed' },
                { key: 'outstanding_amount', label: 'Openstaand' }
            ],
            pageSize: 50,
            quickViewUrl: '/customers/api/{id}/detail/',
            onFetchSuccess: function (data) {
                if (data.categories) this.categories = data.categories;
            },
            onInit: function () {
                var self = this;
                loadWeetje().then(function (w) { self.weetje = w; });
                // Deep-link vanuit de klantgroep-kaart: ?price_category=<id>&alleen_afwijkend=1
                var qs = new URLSearchParams(window.location.search);
                if (qs.get('alleen_afwijkend') === '1') this.alleenAfwijkend = true;
                var pc = parseInt(qs.get('price_category'), 10);
                if (!isNaN(pc)) this.filterCategoryId = pc;
            }
        }), {
            // === Customer-specific state ===
            categories: [],
            weetje: null,
            alleenAfwijkend: false,
            filterCategoryId: null,

            fetchItems: function (append) {
                var self = this;
                this.loading = true;

                var params = new URLSearchParams();
                params.set('tab', this.activeTab || 'alle');

                if (this.search) params.set('search', this.search);
                if (this.alleenAfwijkend) params.set('alleen_afwijkend', '1');
                if (this.filterCategoryId) params.set('price_category', String(this.filterCategoryId));
                params.set('sort', this.sort.key);
                params.set('order', this.sort.order);
                params.set('limit', '50');
                params.set('offset', String(this.offset));

                fetch('/customers/api/list/?' + params.toString(), {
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
                        if (data.categories) {
                            self.categories = data.categories;
                        }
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

            // === Customer-specific methods ===

            overrideFieldsText: function (item) {
                if (!item.deviating_fields || !item.deviating_fields.length) return '';
                return item.deviating_fields.join(', ');
            },

            overrideTooltip: function (item) {
                return zin(gettext('Wijkt af van klantgroep: %(velden)s'), { velden: this.overrideFieldsText(item) });
            },

            accountTooltip: function (item) {
                if (!item.has_account) return '';
                return item.account_is_active ? gettext('Webshop-account actief') : gettext('Webshop-account inactief');
            },

            orderCountText: function (aantal) {
                return zin(ngettext('%(aantal)s bestelling', '%(aantal)s bestellingen', aantal), { aantal: aantal });
            },

            formatOrderDate: function (dateStr) {
                if (!dateStr) return '';
                return new Date(dateStr + 'T00:00:00').toLocaleDateString(locale, { day: 'numeric', month: 'short' });
            },

            deepFilterLabel: function () {
                var self = this;
                var cat = this.filterCategoryId
                    ? this.categories.find(function (c) { return c.id === self.filterCategoryId; })
                    : null;
                var waarden = { aantal: this.totalCount, categorie: cat ? cat.name : '' };
                if (this.alleenAfwijkend) {
                    return zin(cat ? gettext('Afwijkers in %(categorie)s (%(aantal)s)') : gettext('Afwijkers (%(aantal)s)'), waarden);
                }
                return zin(cat ? gettext('Klanten in %(categorie)s (%(aantal)s)') : gettext('Klanten (%(aantal)s)'), waarden);
            },

            clearDeepFilter: function () {
                this.alleenAfwijkend = false;
                this.filterCategoryId = null;
                this.offset = 0;
                this.fetchItems();
                if (window.history && window.history.replaceState) {
                    window.history.replaceState({}, '', window.location.pathname);
                }
            },

            archiveCustomer: function (id, name) {
                var self = this;
                var item = this.items.find(function (i) { return i.id === id; });
                var isArchived = item && item.is_archived;
                var title = isArchived ? gettext('Klant dearchiveren?') : gettext('Klant archiveren?');
                var desc = isArchived
                    ? zin(gettext('"%(naam)s" wordt weer zichtbaar in de klantenlijst.'), { naam: name })
                    : zin(gettext('"%(naam)s" wordt verborgen uit de klantenlijst.'), { naam: name });
                var confirmText = isArchived ? gettext('Dearchiveren') : gettext('Archiveren');
                showConfirm({
                    title: title,
                    desc: desc,
                    confirmText: confirmText,
                    danger: !isArchived,
                    onConfirm: function () {
                        fetch('/customers/api/' + id + '/archive/', {
                            method: 'POST',
                            headers: {
                                'X-CSRFToken': self._csrfToken(),
                                'X-Requested-With': 'XMLHttpRequest'
                            },
                            credentials: 'same-origin'
                        })
                            .then(function (resp) {
                                if (!resp.ok) throw new Error('Archiveren mislukt');
                                return resp.json();
                            })
                            .then(function (data) {
                                showToast('success', data.message);
                                self.closeMenus();
                                self.closeActionSheet();
                                if (self.qvOpen) self.closeQuickView();
                                self.offset = 0;
                                self.fetchItems();
                            })
                            .catch(function () {
                                showToast('error', gettext('Archiveren mislukt'));
                            });
                    }
                });
            },

            deleteCustomer: function (id) {
                var self = this;
                showConfirm({
                    title: gettext('Klant verwijderen?'),
                    desc: gettext('Dit kan niet ongedaan worden.'),
                    confirmText: pgettext('klant verwijderen', 'Verwijderen'),
                    danger: true,
                    onConfirm: function () {
                        fetch('/customers/api/' + id + '/delete/', {
                            method: 'POST',
                            headers: {
                                'X-CSRFToken': self._csrfToken(),
                                'X-Requested-With': 'XMLHttpRequest'
                            },
                            credentials: 'same-origin'
                        })
                            .then(function (resp) {
                                if (resp.ok) {
                                    showToast('success', gettext('Klant verwijderd'));
                                    self.closeMenus();
                                    self.closeActionSheet();
                                    self.fetchItems();
                                } else if (resp.status === 409) {
                                    resp.json().then(function (data) {
                                        showToast('error', data.message);
                                    });
                                } else {
                                    showToast('error', gettext('Verwijderen mislukt'));
                                }
                            })
                            .catch(function () {
                                showToast('error', gettext('Verwijderen mislukt'));
                            });
                    }
                });
            },

            setCategory: function (customerId, categoryId) {
                var self = this;
                fetch('/customers/api/' + customerId + '/set-category/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': self._csrfToken(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({ price_category_id: categoryId })
                })
                    .then(function (resp) {
                        if (!resp.ok) throw new Error('Wijzigen mislukt');
                        return resp.json();
                    })
                    .then(function (data) {
                        showToast('success', data.message);
                        self.closeMenus();
                        self.closeActionSheet();
                        self.fetchItems();
                    })
                    .catch(function () {
                        showToast('error', gettext('Categorie kon niet gewijzigd worden'));
                    });
            },

            badgeClass: function (slug) {
                var map = { retail: 'bo-badge-warning', wholesale: 'bo-badge-accent' };
                return map[slug] || 'bo-badge-accent';
            },

            accountBadgeClass: function (item) {
                if (!item.has_account) return '';
                return item.account_is_active ? 'c-flag--account-active' : 'c-flag--account-inactive';
            },

            formatTotalSpent: function (value) {
                if (!value || value === '0.00') return '\u2014';
                // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
                return window.BoBedrag.bedrag(parseFloat(value));
            },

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
                if (diff === 0) return gettext('vandaag');
                if (diff === 1) return gettext('gisteren');
                if (diff < 30) return zin(ngettext('%(aantal)s dagen geleden', '%(aantal)s dagen geleden', diff), { aantal: diff });
                return d.toLocaleDateString(locale, { day: 'numeric', month: 'short' });
            },

            _csrfToken: function () {
                var el = document.querySelector('[name=csrfmiddlewaretoken]');
                if (el) return el.value;
                var match = document.cookie.match(/csrftoken=([^;]+)/);
                return match ? match[1] : '';
            }
        });
    });
});
