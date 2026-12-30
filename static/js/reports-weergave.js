/**
 * ReportsWeergave - weergave-helpers voor de Rapportage: trend-chips, brutowinst en marge,
 * filters, de inklapbare tabel (top 15) en de openstaande-facturenmelding.
 * Geladen als los <script> VOOR reports.js en daar ingespreid, zodat reports.js (>400 regels)
 * niet groeit (ADR-0001). Alleen methodes en platte state: een getter overleeft de spread niet.
 */
(function (window) {
    'use strict';

    var gettext = window.django && typeof window.django.gettext === 'function' ? window.django.gettext : function (s) { return s; };
    var ngettext = window.django && typeof window.django.ngettext === 'function' ? window.django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase().slice(0, 2);
    var locale = { en: 'en-GB', de: 'de-DE', fr: 'fr-FR' }[taal] || 'nl-NL';

    // Zoveel rijen staan er standaard; de rest achter "Toon alle".
    var TOP_N = 15;
    // Onder deze grondstofmarge kleurt de marge als aandachtspunt.
    var MARGE_LAAG = 60;

    function weergaveMixin() {
        return {
            filtersOpen: false,
            showAll: false,

            // --- Wat telt: dag, t/m wanneer, prognose en nog niet betaald (productowner 15 dec, 1a 2a 3a) ---
            setDatum: function (datum) {
                if (this.datum === datum) return;
                this.datum = datum;
                this.pushState();
                this.fetchAll();
            },
            korteDatum: function (iso) {
                if (!iso) return '';
                return new Date(iso + 'T00:00:00').toLocaleDateString(locale, { day: 'numeric', month: 'short' });
            },
            // "op afhaal-/bezorgdag · t/m 15 dec": wat de cijfers op deze pagina zijn.
            countsText: function () {
                var dag = this.datum === 'besteld' ? gettext('op besteldag') : gettext('op afhaal-/bezorgdag');
                var delen = [gettext('Omzet excl. btw'), dag];
                if (this.kpi.until && this.kpi.until < (this.dateTo || '')) {
                    delen.push(zin(gettext('t/m vandaag (%(datum)s)'), { datum: this.korteDatum(this.kpi.until) }));
                }
                delen.push(gettext('betaald en nog niet betaald'));
                return delen.join(' \u00b7 ');
            },
            _planned: function () { return parseFloat(this.kpi.planned_excl) || 0; },
            hasPlanned: function () { return this._planned() > 0; },
            // "Prognose € 5.531" en daaronder "€ 820 al besteld na vandaag".
            prognoseText: function () {
                var tot = (parseFloat(this.kpi.revenue_excl) || 0) + this._planned();
                return zin(gettext('Prognose %(totaal)s'), { totaal: this.formatCurrency(tot) });
            },
            plannedText: function () {
                return zin(gettext('%(bedrag)s al besteld na vandaag'), { bedrag: this.formatCurrency(this._planned()) });
            },
            unpaidText: function () {
                var open_ = parseFloat(this.kpi.unpaid_excl) || 0;
                return open_ > 0 ? zin(gettext('waarvan %(bedrag)s nog niet betaald'), { bedrag: this.formatCurrency(open_) }) : '';
            },

            // --- Trend-chips: alleen als er een vorige periode is om mee te vergelijken ---
            trendShown: function (dir) {
                return !!this.kpi.has_previous && (dir === 'up' || dir === 'down');
            },
            trendText: function (dir, pct) {
                var p = Math.round(Math.abs(parseFloat(pct) || 0));
                return (dir === 'up' ? '▲ ' : '▼ ') + p + '%';
            },

            // --- Brutowinst en marge ---
            marginText: function (pct) {
                if (pct === null || pct === undefined) return '—';
                return Math.round(parseFloat(pct)) + '%';
            },
            marginClass: function (pct) {
                if (pct === null || pct === undefined) return 'is-none';
                return parseFloat(pct) < MARGE_LAAG ? 'is-low' : '';
            },
            profitSub: function () {
                if (this.kpi.gross_profit === null) return gettext('Nog geen kostprijzen');
                var dekking = parseFloat(this.kpi.cost_coverage_pct);
                if (!isNaN(dekking) && dekking < 99.5) {
                    return zin(gettext('over %(procent)s van de omzet'), { procent: Math.round(dekking) + '%' });
                }
                return this.trendShown(this.kpi.profit_trend_direction) ? this.trendRef() : this.periodLabel();
            },

            // --- Openstaande facturen ---
            dueText: function () {
                var n = this.kpi.invoice_count, laat = this.kpi.overdue_count;
                var bedrag = this.formatCurrency(this.kpi.outstanding);
                if (laat > 0) {
                    return zin(ngettext('%(bedrag)s openstaand, %(verlopen)s factuur verlopen', '%(bedrag)s openstaand, %(verlopen)s facturen verlopen', laat),
                        { bedrag: bedrag, verlopen: laat });
                }
                return zin(ngettext('%(bedrag)s openstaand in %(aantal)s factuur', '%(bedrag)s openstaand in %(aantal)s facturen', n),
                    { bedrag: bedrag, aantal: n });
            },

            // --- Filters ---
            activeFilterCount: function () {
                return (this.locationFilter ? 1 : 0) + (this.paymentFilter ? 1 : 0) + (this.channelFilter ? 1 : 0);
            },
            clearFilters: function () {
                this.locationFilter = '';
                this.paymentFilter = '';
                this.channelFilter = '';
                this.onFilterChange();
            },

            // --- Tabel ---
            nameKey: function () {
                return this.activeTab === 'debtors' ? 'customer_name'
                    : this.activeTab === 'category' ? 'category_name' : 'product_name';
            },
            rowKey: function (item) {
                return this.activeTab === 'category' ? (item.category_id || 'uncategorized') : item.product_id;
            },
            rowName: function (item) {
                return item[this.nameKey()] || gettext('Zonder naam');
            },
            // Op mobiel vallen kolommen weg; deze regel onder de naam houdt aantal en winst in beeld.
            rowSub: function (item) {
                var delen = [zin(ngettext('%(aantal)sx verkocht', '%(aantal)sx verkocht', item.quantity), { aantal: item.quantity })];
                if (item.gross_profit !== null && item.gross_profit !== undefined) {
                    delen.push(zin(gettext('%(bedrag)s winst'), { bedrag: this.formatCurrency(item.gross_profit) }));
                }
                return delen.join(' · ');
            },
            visibleItems: function () {
                var rows = this.sortedItems;
                return this.showAll ? rows : rows.slice(0, TOP_N);
            },
            hiddenCount: function () {
                return Math.max(this.items.length - TOP_N, 0);
            },
            moreLabel: function () {
                if (this.showAll) return gettext('Toon minder');
                return zin(gettext('Toon alle %(aantal)s'), { aantal: this.items.length });
            },
            // Balkje in de kolom Aandeel: relatief aan de grootste rij, zodat verschillen zichtbaar blijven.
            shareWidth: function (item) {
                var max = 0;
                for (var i = 0; i < this.items.length; i++) {
                    max = Math.max(max, parseFloat(this.items[i].revenue_excl) || 0);
                }
                if (!max) return 0;
                return Math.max(2, Math.round((parseFloat(item.revenue_excl) || 0) / max * 100));
            }
        };
    }

    window.ReportsWeergave = { mixin: weergaveMixin, TOP_N: TOP_N };
})(window);
