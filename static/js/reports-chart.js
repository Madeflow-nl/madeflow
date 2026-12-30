/**
 * ReportsChart - pure SVG-grafiek-helpers + een composeable Alpine-mixin voor
 * de Rapportage-lijngrafiek. Geladen als los <script> VOOR reports.js, zodat
 * reports.js (>400 regels) netto NIET groeit (ADR-0001).
 *
 * Waarom geen <circle>/<line> via x-for: Alpine 3 herkent een <template>
 * binnen SVG-foreign-content niet als template, dus worden de bindings nooit
 * verwerkt (bewezen met de echte Alpine 3.14.8). Daarom: alle numerieke
 * geometrie als <path :d>-strings en de tekst-as-labels via x-html (die
 * correct in de SVG-namespace landt).
 */
(function (window) {
    'use strict';

    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    var gettext = window.django && typeof window.django.gettext === 'function' ? window.django.gettext : function (s) { return s; };
    var ngettext = window.django && typeof window.django.ngettext === 'function' ? window.django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

    // Plot-geometrie in viewBox-coordinaten (0 0 760 260).
    // x loopt van left..right; y van top (hoogste tick) tot bottom (baseline = waarde 0).
    var GEOM = {
        vbW: 760, vbH: 260,
        left: 58, right: 720,
        top: 32, bottom: 212,
        xLabelY: 236,
        dotR: 4
    };

    function round2(n) { return Math.round(n * 100) / 100; }

    function esc(s) {
        return String(s).replace(/[&<>"]/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
        });
    }

    // Lineaire schaal: domein [d0,d1] -> pixelbereik [p0,p1]; geeft een functie terug.
    function scale(domain, range) {
        var d0 = domain[0], span = domain[1] - domain[0];
        var p0 = range[0], p1 = range[1];
        return function (v) {
            if (span === 0) return p0;
            return p0 + ((v - d0) / span) * (p1 - p0);
        };
    }

    // "Nette" y-as ticks van 0 t/m >= max (stap 1/2/2.5/5 * 10^k, ~3 intervallen).
    function yTicks(max) {
        max = Number(max) || 0;
        if (max <= 0) return [0];
        var rough = max / 3;
        var pow = Math.pow(10, Math.floor(Math.log10(rough)));
        var norm = rough / pow;
        var step = (norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10) * pow;
        var ticks = [];
        for (var v = 0; v <= max + 1e-9; v += step) ticks.push(Math.round(v));
        if (ticks[ticks.length - 1] < max) ticks.push(Math.round(ticks[ticks.length - 1] + step));
        return ticks;
    }

    function tickLabel(v) {
        if (v >= 1000) return (v / 1000).toFixed(1).replace('.', ',') + 'k';
        return String(Math.round(v));
    }

    // Monotone-cubic tangenten (Fritsch-Carlson) -> geen overshoot buiten de data.
    function tangents(pts) {
        var n = pts.length, slope = [], m = [], i;
        for (i = 0; i < n - 1; i++) {
            var dx = pts[i + 1].x - pts[i].x;
            slope[i] = dx !== 0 ? (pts[i + 1].y - pts[i].y) / dx : 0;
        }
        m[0] = slope[0];
        m[n - 1] = slope[n - 2];
        for (i = 1; i < n - 1; i++) {
            if (slope[i - 1] * slope[i] <= 0) {
                m[i] = 0; // lokaal extremum -> vlakke tangent, geen overshoot
            } else {
                m[i] = (slope[i - 1] + slope[i]) / 2;
                var a = m[i] / slope[i - 1], b = m[i] / slope[i], t = a * a + b * b;
                if (t > 9) m[i] = (3 / Math.sqrt(t)) * m[i];
            }
        }
        return m;
    }

    // Vloeiend lijn-pad door pixel-punten (monotone cubic, MET clamp op de
    // dataset-min/max zodat de curve nooit onder het minimum of boven het maximum schiet).
    function smoothPath(pts) {
        if (!pts || pts.length === 0) return '';
        if (pts.length === 1) return 'M' + round2(pts[0].x) + ',' + round2(pts[0].y);
        var minY = Infinity, maxY = -Infinity, i;
        for (i = 0; i < pts.length; i++) {
            if (pts[i].y < minY) minY = pts[i].y;
            if (pts[i].y > maxY) maxY = pts[i].y;
        }
        var clamp = function (y) { return y < minY ? minY : y > maxY ? maxY : y; };
        var m = tangents(pts);
        var d = 'M' + round2(pts[0].x) + ',' + round2(pts[0].y);
        for (i = 0; i < pts.length - 1; i++) {
            var dx = pts[i + 1].x - pts[i].x;
            var c1y = clamp(pts[i].y + m[i] * dx / 3);
            var c2y = clamp(pts[i + 1].y - m[i + 1] * dx / 3);
            d += ' C' + round2(pts[i].x + dx / 3) + ',' + round2(c1y)
                + ' ' + round2(pts[i + 1].x - dx / 3) + ',' + round2(c2y)
                + ' ' + round2(pts[i + 1].x) + ',' + round2(pts[i + 1].y);
        }
        return d;
    }

    // Vlak-vulling onder de lijn: zelfde curve, gesloten naar de baseline.
    function areaPath(pts, baselineY) {
        if (!pts || pts.length < 2) return '';
        return smoothPath(pts)
            + ' L' + round2(pts[pts.length - 1].x) + ',' + round2(baselineY)
            + ' L' + round2(pts[0].x) + ',' + round2(baselineY) + ' Z';
    }

    // Dichtstbijzijnde punt bij een pixel-x (alvast voor de COMMIT_4-tooltip).
    function nearestPoint(pts, x) {
        if (!pts || pts.length === 0) return null;
        var best = pts[0], bestD = Math.abs(pts[0].x - x);
        for (var i = 1; i < pts.length; i++) {
            var d = Math.abs(pts[i].x - x);
            if (d < bestD) { bestD = d; best = pts[i]; }
        }
        return best;
    }

    // Een cirkel als path-subpad (twee halve bogen) - vermijdt <circle> via x-for.
    function dotSubpath(x, y, rr) {
        return 'M' + round2(x - rr) + ',' + round2(y)
            + ' a' + rr + ',' + rr + ' 0 1,0 ' + (rr * 2) + ',0'
            + ' a' + rr + ',' + rr + ' 0 1,0 ' + (-rr * 2) + ',0 ';
    }

    // Reeks -> veld in de grafiek-API.
    var SERIE_VELD = { revenue: 'revenue_excl', profit: 'gross_profit', orders: 'order_count' };

    // Composeable mixin: ingespreid in reports.js' Alpine-component. De methodes
    // lezen this.chartItems/period/activeTab en de bestaande this.formatCompact().
    function chartMixin() {
        return {
            // --- State (ingespreid -> reactief) ---
            // chartMetric is de hoofdreeks (schaal, piek, inzichtzin); chartOverlay legt de andere
            // euroreeks eroverheen (omzet + brutowinst op één euro-as); comparePrev tekent de vorige
            // periode gestippeld. Bestellingen is een eigen weergave: een tweede y-as misleidt.
            chartMetric: 'revenue', // 'revenue' | 'profit' | 'orders'
            chartOverlay: true,
            comparePrev: false,
            prevChartItems: [],
            chartSlots: [],         // labels van de hele periode, ook de nog komende buckets
            tipIndex: -1,           // actief tooltip-punt (-1 = geen)

            // Wat er al geweest is wordt de lijn; de rest van de periode alleen as-label.
            setChartItems: function (items) {
                this.chartItems = items.filter(function (b) { return !b.future; });
                this.chartFuture = items.filter(function (b) { return b.future; });
                this.chartSlots = items.map(function (b) { return b.label; });
            },
            chartFuture: [],
            // Prognose-lijn: vanaf het laatste echte punt (plus wat daar nog besteld is) door de
            // komende vakken met wat al besteld is. Alleen bij de omzetlijn.
            _planOn: function () {
                return this.chartMetric !== 'orders' && this.seriesOn('revenue') && this.hasPlanned
                    && this.hasPlanned() && (this.chartItems || []).length > 0;
            },
            _planValues: function () {
                var items = this.chartItems || [], laatst = items.length - 1, uit = [];
                if (laatst < 0) return uit;
                var it = items[laatst];
                uit.push({ i: laatst, v: this._val(it, 'revenue') + (parseFloat(it.planned_excl) || 0) });
                (this.chartFuture || []).forEach(function (b, k) {
                    uit.push({ i: laatst + 1 + k, v: parseFloat(b.planned_excl) || 0 });
                });
                return uit;
            },
            tipPlanned: function () {
                var items = this.chartItems || [], i = this.tipIndex, b;
                b = i < items.length ? items[i] : (this.chartFuture || [])[i - items.length];
                var v = b ? (parseFloat(b.planned_excl) || 0) : 0;
                return v > 0 ? this.formatCurrency(v) : '';
            },
            _metricKey: function () { return SERIE_VELD[this.chartMetric] || 'revenue_excl'; },
            _metricValue: function (item) { return parseFloat(item[this._metricKey()]) || 0; },
            _val: function (item, key) { return item ? (parseFloat(item[SERIE_VELD[key]]) || 0) : 0; },

            // Brutowinst kan alleen als de bakkerij kostprijzen heeft.
            _hasProfit: function () {
                return this.kpi && this.kpi.gross_profit !== null && this.kpi.gross_profit !== undefined;
            },
            seriesOn: function (key) {
                if (this.chartMetric === 'orders' || key === 'orders') return key === this.chartMetric;
                if (key === this.chartMetric) return true;
                return this.chartOverlay && this._hasProfit();
            },
            _visibleKeys: function () {
                var self = this;
                return ['revenue', 'profit', 'orders'].filter(function (k) { return self.seriesOn(k); });
            },
            // Legenda-knoppen: euroreeksen aan/uit (er blijft er altijd één), Bestellingen apart.
            toggleSeries: function (key) {
                this.tipIndex = -1;
                if (key === 'orders' || this.chartMetric === 'orders') {
                    this.chartMetric = this.chartMetric === key ? 'revenue' : key;
                    return;
                }
                if (!this._hasProfit()) { this.chartMetric = key; return; }
                if (!this.seriesOn(key)) { this.chartOverlay = true; return; }
                var ander = key === 'revenue' ? 'profit' : 'revenue';
                if (this.seriesOn(ander)) { this.chartMetric = ander; this.chartOverlay = false; }
            },
            toggleCompare: function () {
                this.comparePrev = !this.comparePrev;
                this.tipIndex = -1;
                if (this.comparePrev) this.loadPrevChart();
            },
            // De grafiek van de periode ervoor (zelfde filters), alleen als de vergelijking aan staat.
            loadPrevChart: function () {
                var self = this;
                var params = new URLSearchParams(this._buildQs().slice(1));
                params.set('offset', String(this.periodOffset - 1));
                fetch(this._urls.chart + '?' + params.toString(), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                }).then(function (r) { return r.json(); })
                    .then(function (d) { self.prevChartItems = d.items || []; })
                    .catch(function () { self.prevChartItems = []; });
            },

            // Alle geometrie in één keer: één y-schaal over alle zichtbare reeksen (ook de vorige
            // periode), x op index. Is de vorige periode langer (lopende maand), dan loopt die
            // gestippeld door en stopt de huidige lijn waar de data stopt.
            chartGeo: function () {
                var self = this;
                var items = this.chartItems || [];
                var prev = this.comparePrev ? (this.prevChartItems || []) : [];
                var keys = this._visibleKeys();
                var max = 0;
                [items, prev].forEach(function (lijst) {
                    lijst.forEach(function (b) {
                        keys.forEach(function (k) { max = Math.max(max, self._val(b, k)); });
                    });
                });
                // De as is deze periode; een langere vorige periode (6 weekvakken tegen 5) wordt
                // afgekapt, zodat elk vak naast zijn tegenhanger staat.
                var plan = this._planOn() ? this._planValues() : [];
                plan.forEach(function (p) { max = Math.max(max, p.v); });
                var vol = this.comparePrev || plan.length > 1;
                var n = vol ? Math.max(items.length, (this.chartSlots || []).length) : items.length;
                prev = prev.slice(0, n);
                var ticks = yTicks(max);
                var sY = scale([0, ticks[ticks.length - 1] || 0], [GEOM.bottom, GEOM.top]);
                var sX = scale([0, Math.max(n - 1, 1)], [GEOM.left, GEOM.right]);
                // Negatieve brutowinst blijft op de nullijn (de as begint bij 0).
                var punten = function (lijst, k) {
                    return lijst.map(function (b, i) {
                        return { x: sX(i), y: sY(Math.max(self._val(b, k), 0)), item: b };
                    });
                };
                var series = {}, prevSeries = {};
                keys.forEach(function (k) { series[k] = punten(items, k); prevSeries[k] = punten(prev, k); });
                series.plan = plan.length > 1 ? plan.map(function (p) { return { x: sX(p.i), y: sY(p.v) }; }) : [];
                // Ankerpunt: het laatste echte punt, zodat de prognose daar aansluit.
                series.planStart = plan.length > 1 ? { x: sX(plan[0].i), y: sY(this._val(items[items.length - 1], 'revenue')) } : null;
                return {
                    pts: series[this.chartMetric] || punten(items, this.chartMetric),
                    series: series, prev: prevSeries, n: n, sX: sX, ticks: ticks, sY: sY
                };
            },

            chartVisible: function () {
                return this.activeTab !== 'debtors' && this.period !== 'day'
                    && (this.chartItems || []).length > 0;
            },
            chartHasLine: function () {
                return (this.chartItems || []).length >= 2;
            },

            chartLinePath: function () { return smoothPath(this.chartGeo().pts); },
            chartAreaPath: function () { return areaPath(this.chartGeo().pts, GEOM.bottom); },
            seriesPath: function (key) {
                var geo = this.chartGeo(), pts = geo.series[key];
                if (!pts || pts.length < 2) return '';
                if (key === 'plan' && geo.series.planStart) {
                    // Eerst recht omhoog van het laatste echte punt naar wat die week nog besteld
                    // staat, dan vloeiend door de komende vakken.
                    var a = geo.series.planStart;
                    return 'M' + round2(a.x) + ',' + round2(a.y) + ' L' + smoothPath(pts).slice(1);
                }
                return smoothPath(pts);
            },
            prevPath: function (key) {
                var pts = this.chartGeo().prev[key];
                return pts && pts.length >= 2 ? smoothPath(pts) : '';
            },
            seriesDots: function (key) {
                var pts = this.chartGeo().series[key] || [], d = '';
                for (var i = 0; i < pts.length; i++) d += dotSubpath(pts[i].x, pts[i].y, GEOM.dotR);
                return d;
            },
            chartDotsPath: function () { return this.seriesDots(this.chartMetric); },

            chartGridPath: function () {
                var geo = this.chartGeo(), d = '';
                for (var i = 0; i < geo.ticks.length; i++) {
                    var y = round2(geo.sY(geo.ticks[i]));
                    d += 'M' + GEOM.left + ',' + y + ' L' + GEOM.right + ',' + y + ' ';
                }
                return d;
            },

            chartYLabels: function () {
                var geo = this.chartGeo(), out = '';
                for (var i = 0; i < geo.ticks.length; i++) {
                    var y = round2(geo.sY(geo.ticks[i])) + 4;
                    out += '<text x="' + (GEOM.left - 10) + '" y="' + y + '" text-anchor="end">'
                        + esc(tickLabel(geo.ticks[i])) + '</text>';
                }
                return out;
            },

            // Labels van de huidige periode, ook de nog komende buckets.
            chartXLabels: function () {
                var geo = this.chartGeo(), n = geo.n, out = '';
                var items = this.chartItems || [], prev = this.comparePrev ? (this.prevChartItems || []) : [];
                var every = n > 8 ? Math.ceil(n / 7) : 1;
                for (var i = 0; i < n; i++) {
                    if (i % every !== 0 && i !== n - 1) continue;
                    var label = items[i] ? items[i].label : ((this.chartSlots || [])[i] || (prev[i] ? prev[i].label : ''));
                    out += '<text x="' + round2(geo.sX(i)) + '" y="' + GEOM.xLabelY + '" text-anchor="middle">'
                        + esc(label) + '</text>';
                }
                return out;
            },

            // Kop boven de grafiek, metric-aware (gebonden in de template via
            // x-text="chartHeading()").
            chartHeading: function () {
                var beide = this.chartMetric !== 'orders' && this.seriesOn('revenue') && this.seriesOn('profit');
                var koppen = beide ? {
                    week: gettext('Omzet en brutowinst per dag'), month: gettext('Omzet en brutowinst per week'),
                    quarter: gettext('Omzet en brutowinst per week'), year: gettext('Omzet en brutowinst per maand')
                } : {
                    orders: { day: gettext('Bestellingen per uur'), week: gettext('Bestellingen per dag'), month: gettext('Bestellingen per week'), quarter: gettext('Bestellingen per week'), year: gettext('Bestellingen per maand') },
                    profit: { week: gettext('Brutowinst per dag'), month: gettext('Brutowinst per week'), quarter: gettext('Brutowinst per week'), year: gettext('Brutowinst per maand') },
                    revenue: { day: gettext('Omzet per uur'), week: gettext('Omzet per dag'), month: gettext('Omzet per week'), quarter: gettext('Omzet per week'), year: gettext('Omzet per maand') }
                }[this.chartMetric] || {};
                return koppen[this.period] || koppen.week || '';
            },

            chartAriaLabel: function () {
                var self = this, items = this.chartItems || [];
                if (items.length < 2) return gettext('Grafiek');
                var maxV = -Infinity, maxLabel = '';
                for (var i = 0; i < items.length; i++) {
                    var v = self._metricValue(items[i]);
                    if (v > maxV) { maxV = v; maxLabel = items[i].label; }
                }
                var maxStr = this.chartMetric === 'orders' ? zin(ngettext('%(aantal)s bestellingen', '%(aantal)s bestellingen', maxV), { aantal: maxV }) : this.formatCompact(maxV);
                return zin(gettext('%(kop)s, lijngrafiek met %(punten)s punten. Hoogste %(waarde)s op %(label)s.'),
                    { kop: this.chartHeading(), punten: items.length, waarde: maxStr, label: maxLabel });
            },

            // --- COMMIT_2: piekmarkering (COMMIT_4: volgt de actieve metric) ---
            // De piek (max van de actieve metric); alleen zinvol met een lijn (>= 2 punten).
            _peak: function () {
                var self = this, items = this.chartItems || [];
                if (items.length < 2) return null;
                var idx = 0, maxV = -Infinity;
                for (var i = 0; i < items.length; i++) {
                    var v = self._metricValue(items[i]);
                    if (v > maxV) { maxV = v; idx = i; }
                }
                return { index: idx, item: items[idx], value: maxV };
            },
            peakPoint: function () {
                var pk = this._peak();
                if (!pk) return { x: 0, y: 0 };
                return this.chartGeo().pts[pk.index];
            },
            peakLabel: function () {
                var pk = this._peak();
                if (!pk) return '';
                return zin(gettext('piek %(waarde)s'), { waarde: this.chartMetric === 'orders' ? pk.value : this.formatCompact(pk.value) });
            },
            // Label boven het piekbolletje, geklemd binnen het plot-vlak (niet buiten de SVG).
            peakLabelPos: function () {
                var p = this.peakPoint();
                // Geen ruimte boven het bolletje (piek tegen de bovenrand): label eronder,
                // anders valt de tekst over het bolletje heen.
                var boven = p.y - 14;
                return {
                    x: Math.min(Math.max(p.x, GEOM.left + 56), GEOM.right - 40),
                    y: boven >= GEOM.top - 18 ? boven : p.y + 24
                };
            },

            // --- COMMIT_2: inzicht-zin (COMMIT_4: volgt de actieve metric) ---
            // Het %-segment kleurt semantisch (success/error); prefix/peak blijven neutraal.
            // Trendbron schakelt mee: revenue -> kpi.trend_*, orders -> kpi.order_trend_*.
            _trendDir: function () {
                return { orders: this.kpi.order_trend_direction, profit: this.kpi.profit_trend_direction }[this.chartMetric] || this.kpi.trend_direction;
            },
            _trendPct: function () {
                return { orders: this.kpi.order_trend_percent, profit: this.kpi.profit_trend_percent }[this.chartMetric] || this.kpi.trend_percent;
            },
            insightVisible: function () { return this.chartHasLine(); },
            _insightTrendActive: function () {
                var dir = this._trendDir();
                // Zonder vorige periode is er niets te vergelijken (geen "groeide 0%").
                return !!this.kpi.has_previous && (dir === 'up' || dir === 'down') && (parseFloat(this._trendPct()) || 0) !== 0;
            },
            insightHasTrend: function () { return this._insightTrendActive(); },
            // Segmenten zijn whitespace-tolerant: prefix zonder sluitspatie, delta
            // eindigt op een punt, peak is een zelfstandige zin. De HTML-spatie
            // tussen de inline-spans valt zo altijd op de juiste plek (en collabeert
            // tot 1 spatie), ongeacht hoe djLint de spans afbreekt.
            insightPrefix: function () {
                if (!this._insightTrendActive()) return '';
                var thisWord = {
                    week: gettext('deze week'), month: gettext('deze maand'),
                    quarter: gettext('dit kwartaal'), year: gettext('dit jaar')
                }[this.period] || gettext('deze periode');
                var up = this._trendDir() === 'up';
                var zinnen = {
                    orders: up ? gettext('Je aantal bestellingen groeide %(periode)s') : gettext('Je aantal bestellingen daalde %(periode)s'),
                    profit: up ? gettext('Je brutowinst groeide %(periode)s') : gettext('Je brutowinst daalde %(periode)s')
                }[this.chartMetric] || (up ? gettext('Je omzet groeide %(periode)s') : gettext('Je omzet daalde %(periode)s'));
                return zin(zinnen, { periode: thisWord });
            },
            insightDelta: function () {
                if (!this._insightTrendActive()) return '';
                var p = Math.round(Math.abs(parseFloat(this._trendPct()) || 0));
                var ref = {
                    week: gettext('vorige week'), month: gettext('vorige maand'),
                    quarter: gettext('vorig kwartaal'), year: gettext('vorig jaar')
                }[this.period] || gettext('vorige periode');
                return zin(gettext('%(procent)s t.o.v. %(periode)s.'), { procent: p + '%', periode: ref });
            },
            insightPeakText: function () {
                var pk = this._peak();
                if (!pk) return '';
                var orders = this.chartMetric === 'orders';
                var val = orders ? zin(ngettext('%(aantal)s bestellingen', '%(aantal)s bestellingen', pk.value), { aantal: pk.value }) : this.formatCompact(pk.value);
                // De piek heet naar de balk: een dag in een week, een week in maand/kwartaal, een maand in een jaar.
                var zinnen = this.period === 'year'
                    ? (orders ? gettext('Drukste maand: %(label)s, %(waarde)s.') : gettext('Beste maand: %(label)s, %(waarde)s.'))
                    : (this.period === 'month' || this.period === 'quarter')
                        ? (orders ? gettext('Drukste week: %(label)s, %(waarde)s.') : gettext('Beste week: %(label)s, %(waarde)s.'))
                        : (orders ? gettext('Drukste dag: %(label)s, %(waarde)s.') : gettext('Beste dag: %(label)s, %(waarde)s.'));
                var uit = zin(zinnen, { label: pk.item.label, waarde: val });
                if (this.chartMetric !== 'orders' && this.seriesOn('revenue') && this.seriesOn('profit')
                    && this.kpi.gross_margin_pct !== null && this.kpi.gross_margin_pct !== undefined) {
                    uit += ' ' + zin(gettext('Het gat tussen de lijnen is je grondstof; marge %(procent)s.'),
                        { procent: Math.round(parseFloat(this.kpi.gross_margin_pct)) + '%' });
                }
                return uit;
            },

            // --- COMMIT_4: aanwijs-tooltip (hover desktop + tap mobiel) ---
            // Index van het dichtstbijzijnde punt bij de aanwijzer, over de hele x-as (ook voorbij
            // de huidige data als de vorige periode langer doorloopt).
            _pointAt: function (ev) {
                var geo = this.chartGeo();
                if (!geo.n) return -1;
                var rect = ev.currentTarget.getBoundingClientRect();
                if (!rect.width) return -1;
                var vbX = (ev.clientX - rect.left) / rect.width * GEOM.vbW;
                var i = Math.round((vbX - GEOM.left) / (GEOM.right - GEOM.left) * Math.max(geo.n - 1, 1));
                return Math.min(Math.max(i, 0), geo.n - 1);
            },
            // Muis: hover toont/volgt. Touch wordt hier genegeerd (gaat via onChartTap),
            // anders zou de pointermove vlak voor de tap de tooltip meteen weer sluiten.
            onChartMove: function (ev) {
                if (ev.pointerType === 'touch') return;
                this.tipIndex = this._pointAt(ev);
            },
            // Alleen muis-leave wist; bij touch verdwijnt de pointer na de tap
            // (pointerleave) - dat zou de net getoonde tooltip meteen sluiten.
            onChartLeave: function (ev) {
                if (ev && ev.pointerType === 'touch') return;
                this.tipIndex = -1;
            },
            // Touch: tap toont; tweede tap op hetzelfde punt verbergt. Muis-clicks negeren.
            onChartTap: function (ev) {
                if (ev.pointerType !== 'touch') return;
                var idx = this._pointAt(ev);
                this.tipIndex = (idx === this.tipIndex) ? -1 : idx;
            },
            tipActive: function () {
                return this.chartHasLine() && this.tipIndex >= 0 && this.tipIndex < this.chartGeo().n;
            },
            tipPoint: function () {
                var geo = this.chartGeo(), i = this.tipIndex;
                var p = (geo.pts[i]) || (geo.prev[this.chartMetric] || [])[i];
                return p || { x: 0, y: 0 };
            },
            _tipItem: function () { return (this.chartItems || [])[this.tipIndex] || null; },
            _tipPrev: function () {
                if (!this.comparePrev || this.tipIndex >= this.chartGeo().n) return null;
                return (this.prevChartItems || [])[this.tipIndex] || null;
            },
            tipDayLabel: function () {
                var it = this._tipItem(), vorig = this._tipPrev();
                var nu = it ? it.label : ((this.chartSlots || [])[this.tipIndex] || '');
                return vorig ? zin(gettext('%(nu)s (vorige: %(toen)s)'), { nu: nu, toen: vorig.label }) : nu;
            },
            tipHasNow: function () { return !!this._tipItem(); },
            tipRevenue: function () { var it = this._tipItem(); return it ? this.formatCurrency(it.revenue_excl) : ''; },
            tipProfit: function () {
                var it = this._tipItem();
                return it && it.gross_profit !== undefined ? this.formatCurrency(it.gross_profit) : '';
            },
            // Marge van dit punt: winst / omzet met kostprijs (zoals de tegel), leeg zonder kostprijzen.
            tipMargin: function () {
                var it = this._tipItem(), basis = it ? parseFloat(it.costed_revenue) : 0;
                if (!it || !basis) return '\u2014';
                return Math.round(parseFloat(it.gross_profit) / basis * 100) + '%';
            },
            tipOrders: function () { var it = this._tipItem(); return it ? it.order_count : 0; },
            // Vorige periode in de tooltip: dezelfde zichtbare reeksen, korter genoteerd.
            tipPrevText: function () {
                var vorig = this._tipPrev(), self = this;
                if (!vorig) return '';
                return this._visibleKeys().map(function (k) {
                    return k === 'orders' ? String(vorig.order_count) : self.formatCompact(self._val(vorig, k));
                }).join(' \u00b7 ');
            },
            // Tooltip-positie in % van het plot-vlak (geklemd zodat het kaartje niet uit beeld valt).
            tipLeftPct: function () { return Math.min(Math.max(this.tipPoint().x / GEOM.vbW * 100, 14), 86); },
            tipTopPct: function () { return this.tipPoint().y / GEOM.vbH * 100; }
        };
    }

    window.ReportsChart = {
        scale: scale,
        smoothPath: smoothPath,
        areaPath: areaPath,
        yTicks: yTicks,
        tickLabel: tickLabel,
        nearestPoint: nearestPoint,
        chartMixin: chartMixin
    };
})(window);
