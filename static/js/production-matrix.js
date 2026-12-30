/**
 * Production Matrix Controller — Alpine.js component
 *
 * Fetches production data per day via the dag-API, keeps it in memory
 * for the full period.  Optimistic UI on save, URL state for period
 * and filter.
 *
 * Data bootstrap via window.__matrixData (Django inline script).
 * Usage: <div x-data="productionMatrix"> ... </div>
 */

/* Max number of days allowed in a custom date range (server-side setting candidate). */
var MAX_MATRIX_DAYS = 7;
document.addEventListener('alpine:init', function () {
    var DEBOUNCE_MS = 400;
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
    // Dag- en maandnamen volgen de paginataal; Nederlands blijft nl-NL.
    var paginaTaal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    var datumTaal = paginaTaal === 'nl' ? 'nl-NL' : paginaTaal;

    Alpine.data('productionMatrix', function () {
        var d = window.__matrixData;
        var days = d.days || [];
        var catProducts = d.catProducts || {};
        var dagApiUrlTemplate = d.dagApiUrl || '';
        var bestellersUrlTemplate = d.bestellersUrl || '';
        var correctieUrl = d.correctieUrl || '';

        // Day name formatters (Dutch locale)
        var shortDayFmt = new Intl.DateTimeFormat(datumTaal, { weekday: 'short' });
        var longDayFmt = new Intl.DateTimeFormat(datumTaal, {
            weekday: 'long', day: 'numeric', month: 'short'
        });

        // Today as ISO string
        var now = new Date();
        var todayStr = now.toISOString().split('T')[0];

        // Total product count (from server-rendered categories)
        var totalProductCount = 0;
        var allPids = [];
        Object.keys(catProducts).forEach(function (cat) {
            totalProductCount += catProducts[cat].length;
            allPids = allPids.concat(catProducts[cat]);
        });

        // Pre-populate order/stock data from __matrixData for instant render.
        // Converts index-based arrays to { pid: { dateStr: qty } } format.
        var initialOrder = {};
        var initialStock = {};
        var rawOrder = d.orderData || {};
        var rawStock = d.stockData || {};
        Object.keys(rawOrder).forEach(function (pid) {
            initialOrder[pid] = {};
            for (var i = 0; i < days.length; i++) {
                initialOrder[pid][days[i]] = rawOrder[pid][i] || 0;
            }
        });
        Object.keys(rawStock).forEach(function (pid) {
            initialStock[pid] = {};
            for (var i = 0; i < days.length; i++) {
                initialStock[pid][days[i]] = rawStock[pid][i] || 0;
            }
        });
        // Eigen verkooppunten: intern totaal, per punt en buiten het deeg, zelfde vorm.
        var perDag = function (raw, leeg) {
            var uit = {};
            Object.keys(raw || {}).forEach(function (pid) {
                uit[pid] = {};
                for (var i = 0; i < days.length; i++) {
                    uit[pid][days[i]] = raw[pid][i] || leeg;
                }
            });
            return uit;
        };

        return Object.assign({
            // ── State (bound by template) ────────────────────────
            currentPeriod: 'week',
            currentFilter: 'alles',
            customStart: d.dateFrom || '',
            customEnd: d.dateTo || '',
            dateError: '',
            selectedDay: null,
            selectedDayTitle: '',
            saving: false,
            loading: false,
            totalProducts: totalProductCount,
            qvShowActive: false,

            // Mobile day navigation
            mobileDay: 0,
            mobileDayCount: 0,

            // Voorraad (maak-artikel): welk product is uitgeklapt / in edit-modus.
            openVoorraad: null,
            editingVoorraad: null,
            voorraadEditValue: null,

            // ── Internal data ────────────────────────────────────
            _orderData: initialOrder,
            _stockData: initialStock,
            _internData: perDag(d.internData, 0),
            _puntenData: perDag(d.puntenData, []),
            _buitenDeegData: perDag(d.buitenDeegData, 0),
            // Uitklaprij per verkooppunt (bij twee of meer punten).
            _puntenOpen: {},
            _collapsedCats: {},
            _availableData: {},
            _bovenLimietData: {},
            _ruimteUitlegData: {},
            // Uitklaprij "wie heeft besteld": welke producten open staan, en de
            // opgehaalde lijsten per product + dag.
            _bestellersOpen: {},
            _bestellers: {},
            _saveTimer: null,
            _pendingSave: false,
            _snapshot: null,
            _voorraadStanden: d.voorraadStanden || {},

            // ── Lifecycle ────────────────────────────────────────

            init: function () {
                var self = this;

                // Explicitly initialize all categories as open (not collapsed)
                Object.keys(catProducts).forEach(function (cat) {
                    self._collapsedCats[cat] = false;
                });

                // Read initial state from data attributes
                this.currentPeriod = this.$el.dataset.period || 'week';
                this.currentFilter = this.$el.dataset.filter || 'actief';

                // Read custom dates / filter from URL params
                var params = new URLSearchParams(window.location.search);
                if (params.get('start_date')) this.customStart = params.get('start_date');
                if (params.get('end_date')) this.customEnd = params.get('end_date');
                if (params.get('filter')) this.currentFilter = params.get('filter');

                // Mobile day navigation: set count and default to today
                this.mobileDayCount = days.length;
                for (var i = 0; i < days.length; i++) {
                    if (days[i] === todayStr) {
                        this.mobileDay = i;
                        break;
                    }
                }

                // Load fresh data from dag-API
                this.loadPeriod();

                // Over de weekgrens gekomen via de dagpijlen (?dag=): de server gaf
                // de dag alleen mee als die in het getoonde bereik valt.
                if (d.selectedDay) this.selectDay(d.selectedDay);

                // Limieten-modal heeft opgeslagen: ververs de getoonde dag uit
                // de server-response (nooit uit lokale invoer; verspring-bug).
                // De kopieer-modal heeft extra's naar een dag gezet: idem.
                window.addEventListener('stock-copied', function (e) {
                    var dag = e.detail && e.detail.date;
                    if (!dag || days.indexOf(dag) === -1) return;
                    self._fetchDay(dag).then(function (data) {
                        self._applyDayData(dag, data);
                    });
                });
                window.addEventListener('limits-saved', function () {
                    if (!self.selectedDay) return;
                    self._fetchDay(self.selectedDay).then(function (data) {
                        self._applyDayData(self.selectedDay, data);
                    });
                });

                // Browser back/forward
                window.addEventListener('popstate', function () {
                    var p = new URLSearchParams(window.location.search);
                    var newPeriod = p.get('period') || 'week';

                    // Period change needs server-rendered columns → reload
                    if (newPeriod !== self.currentPeriod) {
                        window.location.reload();
                        return;
                    }

                    // Filter-only change: restore client-side
                    self.currentFilter = p.get('filter') || 'actief';
                    self.selectedDay = null;
                    self.selectedDayTitle = '';
                });
            },

            // ── Data loading ─────────────────────────────────────

            loadPeriod: async function () {
                this.loading = true;
                var self = this;
                var results = await Promise.allSettled(
                    days.map(function (dateStr) {
                        return self._fetchDay(dateStr);
                    })
                );
                var failed = 0;
                results.forEach(function (result, i) {
                    if (result.status === 'fulfilled') {
                        self._applyDayData(days[i], result.value);
                    } else {
                        failed++;
                    }
                });
                if (failed > 0) {
                    showToast('error', zin(gettext('%(aantal)s dag(en) konden niet geladen worden'), { aantal: failed }));
                }
                this.loading = false;
            },

            _fetchDay: async function (dateStr) {
                var url = dagApiUrlTemplate.replace('__DATE__', dateStr);
                var resp = await fetch(url);
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                return resp.json();
            },

            _applyDayData: function (dateStr, data) {
                var self = this;
                (data.categories || []).forEach(function (cat) {
                    (cat.products || []).forEach(function (p) {
                        if (!self._orderData[p.product_id]) {
                            self._orderData[p.product_id] = {};
                        }
                        if (!self._stockData[p.product_id]) {
                            self._stockData[p.product_id] = {};
                        }
                        self._orderData[p.product_id][dateStr] = p.besteld || 0;
                        self._stockData[p.product_id][dateStr] = p.extra || 0;
                        ['_internData', '_puntenData', '_buitenDeegData'].forEach(function (k) {
                            if (!self[k][p.product_id]) self[k][p.product_id] = {};
                        });
                        self._internData[p.product_id][dateStr] = p.intern || 0;
                        self._puntenData[p.product_id][dateStr] = p.punten || [];
                        self._buitenDeegData[p.product_id][dateStr] = p.buiten_deeg || 0;
                        // Ruimte-kolom: wat de webshop nog kan, of hij boven de
                        // limiet zit, en de zin voor het ballonnetje.
                        if (!self._availableData[p.product_id]) self._availableData[p.product_id] = {};
                        if (!self._bovenLimietData[p.product_id]) self._bovenLimietData[p.product_id] = {};
                        if (!self._ruimteUitlegData[p.product_id]) self._ruimteUitlegData[p.product_id] = {};
                        self._availableData[p.product_id][dateStr] = p.available != null ? p.available : null;
                        self._bovenLimietData[p.product_id][dateStr] = p.boven_limiet || 0;
                        self._ruimteUitlegData[p.product_id][dateStr] = p.ruimte_uitleg || null;
                    });
                });
            },

            // ── Navigation ───────────────────────────────────────

            setPeriod: function (period) {
                this.currentPeriod = period;
                if (period === 'custom') return;
                window.location.href = '?period=' + encodeURIComponent(period);
            },

            applyCustom: function () {
                if (!this.customStart || !this.customEnd) {
                    this.dateError = '';
                    return;
                }
                var start = new Date(this.customStart);
                var end = new Date(this.customEnd);
                var diffDays = Math.round((end - start) / (1000 * 60 * 60 * 24));
                if (diffDays <= 0) {
                    this.dateError = gettext('Einddatum moet na begindatum liggen');
                    return;
                }
                if (diffDays > MAX_MATRIX_DAYS) {
                    showToast('error', zin(gettext('Maximaal %(aantal)s dagen tegelijk'), { aantal: MAX_MATRIX_DAYS }));
                    return;
                }
                this.dateError = '';
                window.location.href = '?period=custom' +
                    '&start_date=' + encodeURIComponent(this.customStart) +
                    '&end_date=' + encodeURIComponent(this.customEnd);
            },

            navigatePrev: function () {
                var numDays = days.length || 1;
                var from = new Date(d.dateFrom);
                from.setDate(from.getDate() - numDays);
                var to = new Date(from);
                to.setDate(to.getDate() + numDays - 1);
                this._navigateToRange(from, to);
            },

            navigateNext: function () {
                var numDays = days.length || 1;
                var from = new Date(d.dateTo);
                from.setDate(from.getDate() + 1);
                var to = new Date(from);
                to.setDate(to.getDate() + numDays - 1);
                this._navigateToRange(from, to);
            },

            mobilePrev: function () {
                if (this.mobileDay > 0) this.mobileDay--;
            },

            mobileNext: function () {
                if (this.mobileDay < this.mobileDayCount - 1) this.mobileDay++;
            },

            mobileDayLabel: function () {
                if (this.mobileDay < 0 || this.mobileDay >= days.length) return '';
                var dt = new Date(days[this.mobileDay] + 'T12:00:00');
                var label = longDayFmt.format(dt);
                return label.charAt(0).toUpperCase() + label.slice(1);
            },

            isMobileDay: function (dayIdx) {
                return dayIdx === this.mobileDay;
            },

            _navigateToRange: function (from, to) {
                var fromStr = from.toISOString().split('T')[0];
                var toStr = to.toISOString().split('T')[0];
                window.location.href = '?period=custom' +
                    '&start_date=' + encodeURIComponent(fromStr) +
                    '&end_date=' + encodeURIComponent(toStr);
            },

            setFilter: function (filter) {
                this.currentFilter = filter;
                var params = new URLSearchParams(window.location.search);
                if (filter !== 'alles') {
                    params.set('filter', filter);
                } else {
                    params.delete('filter');
                }
                history.pushState(null, '', window.location.pathname + '?' + params.toString());
            },

            isProductVisible: function (productId) {
                if (this.currentFilter === 'alles') return true;
                for (var i = 0; i < days.length; i++) {
                    var dateStr = days[i];
                    var order = (this._orderData[productId] && this._orderData[productId][dateStr]) || 0;
                    var stock = (this._stockData[productId] && this._stockData[productId][dateStr]) || 0;
                    if (order + stock + this._intern(productId, dateStr) > 0) return true;
                }
                return false;
            },

            // ── Category collapse ────────────────────────────────

            toggleCat: function (name) {
                this._collapsedCats[name] = !this._collapsedCats[name];
            },

            isCatCollapsed: function (name) {
                return !!this._collapsedCats[name];
            },

            // ── Day headers ──────────────────────────────────────

            getDayName: function (idx) {
                if (idx < 0 || idx >= days.length) return '';
                var dt = new Date(days[idx] + 'T12:00:00');
                var name = shortDayFmt.format(dt).replace('.', '');
                return name.charAt(0).toUpperCase() + name.slice(1);
            },

            getDayDate: function (idx) {
                if (idx < 0 || idx >= days.length) return '';
                var dt = new Date(days[idx] + 'T12:00:00');
                return dt.getDate() + '/' + (dt.getMonth() + 1);
            },

            isToday: function (dateStr) {
                return dateStr === todayStr;
            },

            // ── Matrix totals ────────────────────────────────────

            getDayTotal: function (pid, dayIdx) {
                if (dayIdx < 0 || dayIdx >= days.length) return 0;
                var dateStr = days[dayIdx];
                var order = (this._orderData[pid] && this._orderData[pid][dateStr]) || 0;
                var stock = (this._stockData[pid] && this._stockData[pid][dateStr]) || 0;
                return order + stock + this._intern(pid, dateStr);
            },

            // Interne bestellingen (eigen verkooppunten) op een dag; telt mee in het totaal.
            _intern: function (pid, dateStr) {
                return (this._internData[pid] && this._internData[pid][dateStr]) || 0;
            },

            getWeekTotal: function (pid) {
                var sum = 0;
                for (var i = 0; i < days.length; i++) {
                    sum += this.getDayTotal(pid, i);
                }
                return sum;
            },

            getCatDayTotal: function (catName, dayIdx) {
                var pids = catProducts[catName] || [];
                var sum = 0;
                for (var i = 0; i < pids.length; i++) {
                    sum += this.getDayTotal(pids[i], dayIdx);
                }
                return sum;
            },

            getAllDayTotal: function (dayIdx) {
                var sum = 0;
                for (var i = 0; i < allPids.length; i++) {
                    sum += this.getDayTotal(allPids[i], dayIdx);
                }
                return sum;
            },

            getAllWeekTotal: function () {
                var sum = 0;
                for (var i = 0; i < days.length; i++) {
                    sum += this.getAllDayTotal(i);
                }
                return sum;
            },

            // ── Voorraad (maak-artikel): uitklap + correctie ─────

            toggleVoorraadUitklap: function (pid) {
                this.openVoorraad = (this.openVoorraad === pid) ? null : pid;
                // Sluit een eventuele edit-modus als je de uitklap dichtklapt.
                if (this.openVoorraad !== pid && this.editingVoorraad === pid) {
                    this.cancelVoorraadCorrectie();
                }
            },

            startVoorraadCorrectie: function (pid, huidigeStand) {
                this.editingVoorraad = pid;
                this.voorraadEditValue = huidigeStand;
                var self = this;
                this.$nextTick(function () {
                    var input = self.$refs['voorraadInput' + pid];
                    if (input) { input.focus(); input.select(); }
                });
            },

            cancelVoorraadCorrectie: function () {
                this.editingVoorraad = null;
                this.voorraadEditValue = null;
            },

            saveVoorraadCorrectie: async function (pid, wasStand) {
                var nieuweStand = parseInt(this.voorraadEditValue, 10);
                if (isNaN(nieuweStand) || nieuweStand < 0) {
                    showToast('error', gettext('Ongeldige stand'));
                    return;
                }
                if (nieuweStand === wasStand) { this.cancelVoorraadCorrectie(); return; }

                try {
                    var resp = await fetch(correctieUrl, {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': this._getCsrfToken()
                        },
                        body: JSON.stringify({
                            product: pid,
                            correction_date: todayStr,
                            gecorrigeerde_stand: nieuweStand
                        })
                    });
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    var data = await resp.json();
                    // Server is leidend: update de reactieve stand (chip toont 'm via x-text).
                    this._voorraadStanden[pid] = data.gecorrigeerde_stand;
                    var verschil = data.verschil;
                    if (data.richting === 'derving') {
                        showToast('success', zin(gettext('%(aantal)s als derving geboekt'), { aantal: Math.abs(verschil) }));
                    } else if (data.richting === 'bijgemaakt') {
                        showToast('success', zin(gettext('%(aantal)s bijgemaakt'), { aantal: verschil }));
                    } else {
                        showToast('success', gettext('Voorraad bijgewerkt'));
                    }
                } catch (e) {
                    showToast('error', gettext('Corrigeren mislukt'));
                }
                this.cancelVoorraadCorrectie();
            },

            voorraadStand: function (pid) {
                var v = this._voorraadStanden[pid];
                return (v === undefined || v === null) ? '' : v;
            },

            // ── Helpers ──────────────────────────────────────────

            _getCsrfToken: function () {
                return d.csrfToken
                    || (document.querySelector('[name=csrfmiddlewaretoken]') || {}).value
                    || (document.cookie.match(/csrftoken=([^;]+)/) || [])[1]
                    || '';
            }
        }, window.productionMatrixQv({
            allPids: allPids,
            days: days,
            catProducts: catProducts,
            dagApiUrlTemplate: dagApiUrlTemplate,
            bestellersUrlTemplate: bestellersUrlTemplate,
            longDayFmt: longDayFmt,
            debounceMs: DEBOUNCE_MS
        }));
    });
});
