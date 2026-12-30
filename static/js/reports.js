/**
 * Reports Page Controller — Alpine.js component
 *
 * Manages: tabs (product/category/debtors), period selector with offset navigation,
 * filter dropdowns, KPI tiles with trend, chart, BTW overview, client-side sorting,
 * export, URL state.
 */
document.addEventListener('alpine:init', function () {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    const lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    const locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[lang] || 'nl-NL';
    Alpine.data('reportsPage', function () {
        return {
            // State
            items: [],
            kpi: {
                revenue_excl: '0.00', revenue_incl: '0.00', outstanding: '0.00',
                previous_revenue_excl: '0.00', trend_percent: '0.0', trend_direction: 'flat',
                order_count: 0, avg_order_value: '0.00', total_vat: '0.00',
                vat_low: '0.00', vat_high: '0.00', vat_breakdown: [],
                order_trend_percent: '0.0', order_trend_direction: 'flat',
                avg_trend_percent: '0.0', avg_trend_direction: 'flat',
                invoice_count: 0, overdue_count: 0, has_previous: false,
                gross_profit: null, gross_margin_pct: null, cost_coverage_pct: null,
                profit_trend_percent: '0.0', profit_trend_direction: 'flat'
            },
            chartItems: [],
            totalRevenueIncl: 0,
            loading: false,
            activeTab: 'product',
            // Rapport per keuzelijst (ADR-0025)
            keuzeLijst: '',
            keuzeLijsten: [],
            keuzeRapport: null,
            period: 'week',
            datum: 'lever',         // 'lever' (afhaal-/bezorgdag) | 'besteld'
            periodOffset: 0,
            sortKey: 'revenue_excl',
            sortOrder: 'desc',
            dateFrom: '',
            dateTo: '',

            // Filters
            locationFilter: '',
            paymentFilter: '',
            channelFilter: '',
            locations: [],

            // Export + sync
            exportOpen: false,
            syncLoading: false,
            accountingEnabled: false,
            accountingActive: false,
            accountingProvider: '',
            exportFormat: '',
            exportFormatLabel: '',

            // URLs
            _urls: {},
            _controller: null,

            init: function () {
                this._urls = {
                    product: this.$el.dataset.urlProducts,
                    category: this.$el.dataset.urlCategories,
                    debtors: this.$el.dataset.urlDebtors,
                    keuzelijst: this.$el.dataset.urlKeuzelijst,
                    kpi: this.$el.dataset.urlKpi,
                    chart: this.$el.dataset.urlChart,
                    exportCsv: this.$el.dataset.urlExportCsv,
                    accountingExport: this.$el.dataset.urlAccountingExport,
                    boekhouding: this.$el.dataset.urlBoekhouding,
                    sync: this.$el.dataset.urlSync
                };

                // Parse locations from data attribute
                try {
                    this.locations = JSON.parse(this.$el.dataset.locations || '[]');
                } catch (e) {
                    this.locations = [];
                }

                this.accountingEnabled = this.$el.dataset.accountingEnabled === 'true';
                this.accountingActive = this.$el.dataset.accountingActive === 'true';
                this.accountingProvider = this.$el.dataset.accountingProvider || '';
                this.exportFormat = this.$el.dataset.exportFormat || '';
                this.exportFormatLabel = this.$el.dataset.exportFormatLabel || '';

                // Restore state from URL
                var params = new URLSearchParams(window.location.search);
                if (params.get('tab')) this.activeTab = params.get('tab');
                if (params.get('period')) this.period = params.get('period');
                if (params.get('offset')) this.periodOffset = parseInt(params.get('offset'), 10) || 0;
                if (params.get('sort')) this.sortKey = params.get('sort');
                if (params.get('order')) this.sortOrder = params.get('order');
                if (params.get('location')) this.locationFilter = params.get('location');
                if (params.get('payment')) this.paymentFilter = params.get('payment');
                if (params.get('channel')) this.channelFilter = params.get('channel');
                if (params.get('datum') === 'besteld') this.datum = 'besteld';

                this.fetchAll();
            },

            // Tab switching
            switchTab: function (tab) {
                this.activeTab = tab;
                if (tab === 'debtors') {
                    this.sortKey = 'total';
                } else {
                    this.sortKey = 'revenue_excl';
                }
                this.sortOrder = 'desc';
                this.showAll = false;
                this.pushState();
                this.fetchAll();
            },

            // Period
            setPeriod: function (p) {
                this.period = p;
                this.periodOffset = 0;
                this.pushState();
                this.fetchAll();
            },

            // Period navigation
            prevPeriod: function () {
                this.periodOffset--;
                this.pushState();
                this.fetchAll();
            },

            nextPeriod: function () {
                if (this.periodOffset >= 0) return;
                this.periodOffset++;
                this.pushState();
                this.fetchAll();
            },

            resetToday: function () {
                this.periodOffset = 0;
                this.pushState();
                this.fetchAll();
            },

            // Filters
            onFilterChange: function () {
                this.pushState();
                this.fetchAll();
            },

            // Sort
            toggleSort: function (key) {
                if (this.sortKey === key) {
                    this.sortOrder = this.sortOrder === 'asc' ? 'desc' : 'asc';
                } else {
                    this.sortKey = key;
                    this.sortOrder = 'desc';
                }
                this.pushState();
            },

            get sortedItems() {
                var key = this.sortKey;
                var order = this.sortOrder;
                var copy = this.items.slice();
                var nameKey = this.activeTab === 'debtors' ? 'customer_name'
                    : this.activeTab === 'category' ? 'category_name'
                    : 'product_name';

                copy.sort(function (a, b) {
                    var va, vb;
                    if (key === nameKey) {
                        va = (a[nameKey] || '').toLowerCase();
                        vb = (b[nameKey] || '').toLowerCase();
                        if (va < vb) return order === 'asc' ? -1 : 1;
                        if (va > vb) return order === 'asc' ? 1 : -1;
                        return 0;
                    }
                    va = parseFloat(a[key]) || 0;
                    vb = parseFloat(b[key]) || 0;
                    return order === 'asc' ? va - vb : vb - va;
                });

                return copy;
            },

            // Totals (computed from items)
            get totals() {
                var tab = this.activeTab;
                var result = { quantity: 0, revenue_excl: 0, revenue_incl: 0, tax: 0, total: 0,
                    bucket_0_30: 0, bucket_31_60: 0, bucket_61_90: 0, bucket_90_plus: 0 };
                for (var i = 0; i < this.items.length; i++) {
                    var item = this.items[i];
                    if (tab === 'debtors') {
                        result.total += parseFloat(item.total) || 0;
                        result.bucket_0_30 += parseFloat(item.bucket_0_30) || 0;
                        result.bucket_31_60 += parseFloat(item.bucket_31_60) || 0;
                        result.bucket_61_90 += parseFloat(item.bucket_61_90) || 0;
                        result.bucket_90_plus += parseFloat(item.bucket_90_plus) || 0;
                    } else {
                        result.quantity += parseInt(item.quantity, 10) || 0;
                        result.revenue_excl += parseFloat(item.revenue_excl) || 0;
                        result.revenue_incl += parseFloat(item.revenue_incl) || 0;
                        result.tax += parseFloat(item.tax) || 0;
                    }
                }
                return result;
            },

            // Percentage of total
            // Aandeel in de omzet excl. btw (zoals alles op deze pagina), tegen het KPI-totaal:
            // dat telt elke regel één keer, ook als een product in meerdere groepen zit.
            pctOfTotal: function (revenueExcl) {
                var totaal = parseFloat(this.kpi.revenue_excl) || 0;
                if (!totaal) return '-';
                return (parseFloat(revenueExcl) / totaal * 100).toFixed(1) + '%';
            },

            // Build query string with filters
            _buildQs: function () {
                var params = new URLSearchParams();
                params.set('period', this.period);
                if (this.periodOffset !== 0) params.set('offset', this.periodOffset);
                if (this.locationFilter) params.set('location', this.locationFilter);
                if (this.paymentFilter) params.set('payment', this.paymentFilter);
                if (this.channelFilter) params.set('channel', this.channelFilter);
                if (this.datum === 'besteld') params.set('datum', 'besteld');
                return '?' + params.toString();
            },

            // Data fetching with AbortController
            fetchAll: function () {
                if (this._controller) this._controller.abort();
                this._controller = new AbortController();
                var signal = this._controller.signal;

                this.loading = true;
                var self = this;
                var qs = this._buildQs();
                var tabUrl = this._urls[this.activeTab];
                var tabQs = this.activeTab === 'debtors' ? '' : qs;
                if (this.activeTab === 'keuzelijst' && this.keuzeLijst) {
                    tabQs += (tabQs ? '&' : '?') + 'lijst=' + encodeURIComponent(this.keuzeLijst);
                }

                var fetches = [
                    fetch(tabUrl + tabQs, {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin',
                        signal: signal
                    }).then(function (r) { return r.json(); }),
                    fetch(self._urls.kpi + qs, {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin',
                        signal: signal
                    }).then(function (r) { return r.json(); })
                ];

                // Fetch chart data (not for debtors)
                if (self.activeTab !== 'debtors') {
                    fetches.push(
                        fetch(self._urls.chart + qs, {
                            headers: { 'X-Requested-With': 'XMLHttpRequest' },
                            credentials: 'same-origin',
                            signal: signal
                        }).then(function (r) { return r.json(); })
                    );
                }

                Promise.all(fetches)
                    .then(function (results) {
                        var tabData = results[0];
                        var kpiData = results[1];
                        var chartData = results[2];

                        self.items = tabData.items || [];
                        if (self.activeTab === 'keuzelijst') {
                            self.keuzeLijsten = tabData.lijsten || [];
                            self.keuzeRapport = tabData.rapport;
                            if (tabData.rapport) self.keuzeLijst = String(tabData.rapport.lijst_id);
                            tabData = tabData.rapport || {};
                        }
                        self.dateFrom = tabData.date_from || kpiData.date_from || '';
                        self.dateTo = tabData.date_to || kpiData.date_to || '';
                        self.totalRevenueIncl = parseFloat(tabData.total_revenue_incl) || 0;

                        // Alles wat de KPI-API geeft, met de standaardwaarden als vangnet.
                        self.kpi = Object.assign({}, self.kpi, kpiData, {
                            vat_breakdown: kpiData.vat_breakdown || []
                        });

                        self.setChartItems(chartData ? (chartData.items || []) : []);
                        if (self.comparePrev && chartData) self.loadPrevChart();
                    })
                    .catch(function (err) {
                        if (err.name === 'AbortError') return;
                        if (typeof showToast === 'function') {
                            showToast('error', gettext('Kon rapportagedata niet laden'));
                        }
                    })
                    .finally(function () {
                        self.loading = false;
                    });
            },

            // Chart: pure helpers + SVG-geometrie komen uit reports-chart.js
            // (los <script> ervoor), zodat dit bestand niet groeit (ADR-0001).
            ...window.ReportsChart.chartMixin(),
            // Trend-chips, brutowinst, filters en de inklapbare tabel (reports-weergave.js).
            ...window.ReportsWeergave.mixin(),

            formatCompact: function (val) {
                var n = parseFloat(val) || 0;
                if (n >= 1000) return '\u20ac' + (n / 1000).toFixed(1).replace('.', ',') + 'k';
                return '\u20ac' + Math.round(n);
            },

            // VAT helpers
            vatLabel: function (rate) {
                var r = parseFloat(rate);
                if (r > 1) r = r / 100;
                if (r >= 0.08 && r <= 0.10) return zin(gettext('Laag tarief (%(procent)s)'), { procent: '9%' });
                if (r >= 0.20 && r <= 0.22) return zin(gettext('Hoog tarief (%(procent)s)'), { procent: '21%' });
                if (r === 0 || isNaN(r)) return gettext('Nultarief');
                return r * 100 + '%';
            },

            // Export: GET CSV download with current state as query params
            doExportCsv: function () {
                var qs = this._buildQs();
                qs += '&tab=' + encodeURIComponent(this.activeTab);
                if (this.activeTab === 'keuzelijst' && this.keuzeLijst) {
                    qs += '&lijst=' + encodeURIComponent(this.keuzeLijst);
                }
                window.location.href = this._urls.exportCsv + qs;
                this.exportOpen = false;
            },

            // Export: boekhoudexport CSV in provider-formaat
            doAccountingExport: function () {
                var qs = this._buildQs();
                window.location.href = this._urls.accountingExport + qs;
                this.exportOpen = false;
            },

            // Sync: POST to sync endpoint, show result as toast
            doSyncAccounting: function () {
                var self = this;
                self.syncLoading = true;
                var csrf = document.querySelector('[name=csrfmiddlewaretoken]');
                var body = 'period=' + encodeURIComponent(self.period)
                    + '&offset=' + encodeURIComponent(self.periodOffset);

                fetch(self._urls.sync, {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': csrf ? csrf.value : '',
                        'Content-Type': 'application/x-www-form-urlencoded',
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: body
                })
                .then(function (r) { return r.json(); })
                .then(function (data) {
                    if (data.error) {
                        showToast('error', data.error);
                        return;
                    }
                    var s = data.stats;
                    var dr = data.dr_stats || {total: 0, synced: 0, failed: 0};
                    var parts = [];
                    if (s.total > 0) parts.push(zin(ngettext('%(aantal)s facturen', '%(aantal)s facturen', s.synced), { aantal: s.synced }));
                    if (dr.total > 0) parts.push(zin(ngettext('%(aantal)s dagomzet-boekingen', '%(aantal)s dagomzet-boekingen', dr.synced), { aantal: dr.synced }));
                    var msg = parts.length > 0 ? zin(gettext('%(delen)s verstuurd'), { delen: parts.join(' + ') }) : gettext('Geen boekingen om te versturen');
                    if (s.skipped > 0) msg += ', ' + zin(gettext('%(aantal)s al gesyncet'), { aantal: s.skipped });
                    if (dr.payments_failed > 0) msg += '. ' + zin(gettext('Let op: %(aantal)s dagomzet-betalingen nog niet geregistreerd'), { aantal: dr.payments_failed });
                    var totalFailed = (s.failed || 0) + (dr.failed || 0);
                    if (totalFailed > 0) msg += ', ' + zin(gettext('%(aantal)s mislukt'), { aantal: totalFailed });
                    showToast(totalFailed > 0 || dr.payments_failed > 0 ? 'warning' : 'success', msg);
                })
                .catch(function () { showToast('error', gettext('Sync mislukt')); })
                .finally(function () {
                    self.syncLoading = false;
                    self.exportOpen = false;
                });
            },

            // URL state
            pushState: function () {
                var params = new URLSearchParams();
                params.set('tab', this.activeTab);
                params.set('period', this.period);
                if (this.periodOffset !== 0) params.set('offset', this.periodOffset);
                params.set('sort', this.sortKey);
                params.set('order', this.sortOrder);
                if (this.locationFilter) params.set('location', this.locationFilter);
                if (this.paymentFilter) params.set('payment', this.paymentFilter);
                if (this.channelFilter) params.set('channel', this.channelFilter);
                if (this.datum === 'besteld') params.set('datum', 'besteld');
                var url = window.location.pathname + '?' + params.toString();
                window.history.pushState(null, '', url);
            },

            // Zinnen die het template per tegel en rij gebruikt (hele zinnen, in de paginataal)
            trendRef: function () {
                var woorden = {
                    day: gettext('gisteren'), week: gettext('vorige week'), month: gettext('vorige maand'),
                    quarter: gettext('vorig kwartaal'), year: gettext('vorig jaar')
                };
                var ref = zin(gettext('vs %(periode)s'), { periode: woorden[this.period] || gettext('vorige periode') });
                // Loopt de periode nog, dan vergelijkt de trend met de vorige t/m hetzelfde punt.
                if (this.kpi.period_running && this.kpi.previous_to && this.period !== 'day') {
                    ref += ' ' + zin(gettext('t/m %(datum)s'), { datum: this.korteDatum(this.kpi.previous_to) });
                }
                return ref;
            },
            vatBaseLabel: function (bedrag) {
                return zin(gettext('over %(bedrag)s omzet'), { bedrag: this.formatCurrency(bedrag) });
            },

            // Formatting
            formatCurrency: function (value) {
                // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
                return window.BoBedrag.bedrag(parseFloat(value) || 0);
            },

            periodLabel: function () {
                if (this.periodOffset === 0) {
                    var labels = {
                        day: gettext('Vandaag'),
                        week: gettext('Deze week'),
                        month: gettext('Deze maand'),
                        quarter: gettext('Dit kwartaal'),
                        year: gettext('Dit jaar')
                    };
                    return labels[this.period] || '';
                }
                if (this.periodOffset === -1) {
                    var prevLabels = {
                        day: gettext('Gisteren'),
                        week: gettext('Vorige week'),
                        month: gettext('Vorige maand'),
                        quarter: gettext('Vorig kwartaal'),
                        year: gettext('Vorig jaar')
                    };
                    return prevLabels[this.period] || '';
                }
                // Generic offset label
                return this.dateRangeLabel;
            },

            get dateRangeLabel() {
                if (!this.dateFrom || !this.dateTo) return '';
                var opts = { day: 'numeric', month: 'short', year: 'numeric' };
                var from = new Date(this.dateFrom + 'T00:00:00').toLocaleDateString(locale, opts);
                var to = new Date(this.dateTo + 'T00:00:00').toLocaleDateString(locale, opts);
                if (this.dateFrom === this.dateTo) return from;
                return from + ' \u2014 ' + to;
            }
        };
    });
});
