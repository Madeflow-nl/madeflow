/**
 * Productiematrix: dag-quickview (dagselectie, filter, dagcijfers, Ruimte,
 * extra opslaan).
 *
 * Mixin voor de Alpine-component productionMatrix (production-matrix.js),
 * die hem met Object.assign in zijn eigen object spreidt; `this` is dus de
 * component en de state (selectedDay, _orderData, ...) staat daar.
 * ctx levert de closure-waarden van de component: allPids, catProducts,
 * days, dagApiUrlTemplate, bestellersUrlTemplate, longDayFmt, debounceMs. Kopiëren loopt via de kopieer-modal
 * (static/js/backoffice/kopieer-modal.js).
 */
// Lokale datum als YYYY-MM-DD (geen toISOString: dat is UTC en kan een dag verschuiven).
function isoDag(dt) {
    var mm = String(dt.getMonth() + 1).padStart(2, '0');
    var dd = String(dt.getDate()).padStart(2, '0');
    return dt.getFullYear() + '-' + mm + '-' + dd;
}

window.productionMatrixQv = function (ctx) {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };
    var allPids = ctx.allPids;
    var days = ctx.days;
    var catProducts = ctx.catProducts;
    var dagApiUrlTemplate = ctx.dagApiUrlTemplate;
    var bestellersUrlTemplate = ctx.bestellersUrlTemplate;
    var longDayFmt = ctx.longDayFmt;
    var DEBOUNCE_MS = ctx.debounceMs;

    return {
        // ── Day selection / QuickView ────────────────────────

        selectDay: function (dateStr) {
            if (this.selectedDay === dateStr) {
                this.closeQuickView();
                return;
            }
            this.selectedDay = dateStr;
            // Een andere dag, andere bestellers: uitgeklapte rijen gaan dicht.
            this._bestellersOpen = {};
            this._puntenOpen = {};
            var dt = new Date(dateStr + 'T12:00:00');
            var label = longDayFmt.format(dt);
            this.selectedDayTitle = label.charAt(0).toUpperCase() + label.slice(1);
        },

        closeQuickView: function () {
            this.selectedDay = null;
            this.selectedDayTitle = '';
        },

        // Dagpijlen in de QV-kop. Binnen de geladen dagen: alleen selecteren,
        // geen request. Daarbuiten: de week (ma t/m zo) van de nieuwe dag laden
        // met ?dag=, zodat de quickview daar weer op die dag opengaat.
        shiftSelectedDay: function (delta) {
            if (!this.selectedDay) return;
            var dt = new Date(this.selectedDay + 'T12:00:00');
            dt.setDate(dt.getDate() + delta);
            var nieuw = isoDag(dt);
            if (days.indexOf(nieuw) !== -1) {
                this.selectDay(nieuw);
                return;
            }
            var maandag = new Date(dt);
            maandag.setDate(dt.getDate() - ((dt.getDay() + 6) % 7));
            var zondag = new Date(maandag);
            zondag.setDate(maandag.getDate() + 6);
            window.location.href = '?period=custom&start_date=' + isoDag(maandag)
                + '&end_date=' + isoDag(zondag) + '&dag=' + nieuw;
        },

        // Escape sluit eerst wat er bovenop ligt: staat een modal of het
        // orderpaneel open, dan sluit dat zichzelf en blijft de quickview staan.
        // Deze handler luistert in de capture-fase, dus vóór die van het
        // orderpaneel (base.html), en ziet daardoor nog dat het open was.
        onEscape: function () {
            if (Alpine.store('kopieerModal').open || Alpine.store('limitsModal').open) return;
            if (Alpine.store('quickview') && Alpine.store('quickview').isOpen) return;
            this.closeQuickView();
        },

        // ── Wie heeft besteld (uitklaprij) ──────────────────

        isBestellersOpen: function (pid) {
            return !!this._bestellersOpen[pid];
        },

        toggleBestellers: function (pid) {
            var open = Object.assign({}, this._bestellersOpen);
            open[pid] = !open[pid];
            this._bestellersOpen = open;
            if (open[pid] && !this._bestellers[this._bestellersKey(pid)]) {
                this._laadBestellers(pid, this.selectedDay);
            }
        },

        bestellersVoor: function (pid) {
            return this._bestellers[this._bestellersKey(pid)] || { status: 'laden' };
        },

        _bestellersKey: function (pid) {
            return pid + '|' + this.selectedDay;
        },

        // Elke lijst landt onder zijn eigen product + dag: snel twee rijen
        // openklappen kan dus nooit de lijst van de een bij de ander zetten.
        _laadBestellers: async function (pid, dag) {
            var key = pid + '|' + dag;
            var url = bestellersUrlTemplate.replace('__DATE__', dag).replace('/product/0/', '/product/' + pid + '/');
            var stand;
            try {
                var resp = await fetch(url);
                var data = await resp.json();
                stand = resp.ok
                    ? { status: 'ok', lijst: data.bestellers, totaal: data.totaal }
                    : { status: 'fout', fout: data.message || gettext('De bestellers konden niet geladen worden.') };
            } catch (e) {
                stand = { status: 'fout', fout: gettext('De bestellers konden niet geladen worden.') };
            }
            var alle = Object.assign({}, this._bestellers);
            alle[key] = stand;
            this._bestellers = alle;
        },

        // Tik op een besteller: het bestaande orderpaneel, bladerbaar door
        // alle orders van dit product op deze dag.
        openBesteller: function (pid, orderId) {
            var lijst = this.bestellersVoor(pid).lijst || [];
            window.quickview.open(orderId, lijst.map(function (b) { return b.order_id; }));
        },

        // ── Save (optimistic UI) ─────────────────────────────

        // Het Winkel-vak bindt met :value + @input (geen x-model op een
        // functie-aanroep: dat gaf de console-fout "Left side of assignment").
        debounceSaveForDay: function (pid, raw) {
            var value = Math.max(0, parseInt(raw, 10) || 0);

            var dateStr = this.selectedDay;
            if (!dateStr) return;

            // Snapshot before first optimistic update in this batch
            if (!this._pendingSave) {
                this._snapshot = JSON.parse(JSON.stringify(this._stockData));
                this._pendingSave = true;
            }

            // Optimistic update
            if (!this._stockData[pid]) this._stockData[pid] = {};
            this._stockData[pid][dateStr] = value;

            // Debounce: single timer for the whole day
            clearTimeout(this._saveTimer);
            var self = this;
            this._saveTimer = setTimeout(function () {
                self._saveDay(dateStr);
            }, DEBOUNCE_MS);
        },

        _saveDay: async function (dateStr) {
            // Payload: alleen de producten die sinds de laatste opslag veranderd
            // zijn. Op een dag waarvan het deeg vastligt is "Winkel" een afgeleid
            // getal; een onaangeraakt vak meesturen zou een verouderde waarde als
            // nieuwe wens opslaan.
            var products = [];
            var seen = {};
            var voor = this._snapshot || {};
            Object.keys(catProducts).forEach(function (cat) {
                catProducts[cat].forEach(function (pid) {
                    if (seen[pid]) return;
                    seen[pid] = true;
                    var qty = (this._stockData[pid] && this._stockData[pid][dateStr]) || 0;
                    var was = (voor[pid] && voor[pid][dateStr]) || 0;
                    if (qty === was) return;
                    products.push({ product_id: pid, quantity: qty });
                }.bind(this));
            }.bind(this));

            this.saving = true;
            try {
                var url = dagApiUrlTemplate.replace('__DATE__', dateStr);
                var resp = await fetch(url, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this._getCsrfToken()
                    },
                    body: JSON.stringify({ products: products })
                });
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var data = await resp.json();
                // Server is leidend: overwrite memory with response
                this._applyDayData(dateStr, data);
                showToast('success', gettext('Opgeslagen'));
            } catch (e) {
                // Rollback to pre-edit state
                this._stockData = this._snapshot || this._stockData;
                showToast('error', gettext('Opslaan mislukt'));
            }
            this._snapshot = null;
            this._pendingSave = false;
            this.saving = false;
        },

        // ── QuickView filtering (onafhankelijk van matrix) ──

        isProductVisibleInQv: function (productId) {
            if (!this.qvShowActive) return true;
            if (!this.selectedDay) return true;
            // Actief = er wordt iets gebakken, ook als het alleen voor een eigen verkooppunt is.
            return this.getDayTotalForDay(productId) > 0;
        },

        isCategoryVisibleInQv: function (catName) {
            if (!this.qvShowActive) return true;
            var pids = catProducts[catName] || [];
            for (var i = 0; i < pids.length; i++) {
                if (this.isProductVisibleInQv(pids[i])) return true;
            }
            return false;
        },

        // ── QuickView data ───────────────────────────────────

        getOrderQtyForDay: function (pid) {
            if (!this.selectedDay) return 0;
            return (this._orderData[pid] && this._orderData[pid][this.selectedDay]) || 0;
        },

        getStockQtyForDay: function (pid) {
            if (!this.selectedDay) return 0;
            return (this._stockData[pid] && this._stockData[pid][this.selectedDay]) || 0;
        },

        getDayTotalForDay: function (pid) {
            if (!this.selectedDay) return 0;
            return this.getOrderQtyForDay(pid) + this.getStockQtyForDay(pid) + this.getInternForDay(pid);
        },

        // ── Eigen verkooppunten (interne bestellingen) ───────

        getInternForDay: function (pid) {
            if (!this.selectedDay) return 0;
            return this._intern(pid, this.selectedDay);
        },

        getPuntenForDay: function (pid) {
            if (!this.selectedDay) return [];
            return (this._puntenData[pid] && this._puntenData[pid][this.selectedDay]) || [];
        },

        getAllInternForDay: function () {
            var sum = 0;
            for (var i = 0; i < allPids.length; i++) {
                sum += this.getInternForDay(allPids[i]);
            }
            return sum;
        },

        // Laadlijst-knop alleen als het punt die dag iets besteld heeft.
        heeftPuntOpDag: function (naam) {
            for (var i = 0; i < allPids.length; i++) {
                var punten = this.getPuntenForDay(allPids[i]);
                for (var j = 0; j < punten.length; j++) {
                    if (punten[j].naam === naam && punten[j].aantal > 0) return true;
                }
            }
            return false;
        },

        isPuntenOpen: function (pid) {
            return !!this._puntenOpen[pid];
        },

        togglePunten: function (pid) {
            this._puntenOpen[pid] = !this._puntenOpen[pid];
        },

        // Deeg ligt vast en er is meer besteld dan het deeg geeft: zoveel zelf erbij bakken.
        getBuitenDeegForDay: function (pid) {
            if (!this.selectedDay) return 0;
            return (this._buitenDeegData[pid] && this._buitenDeegData[pid][this.selectedDay]) || 0;
        },

        buitenDeegUitleg: function (pid, product) {
            var aantal = this.getBuitenDeegForDay(pid);
            if (!aantal) return null;
            return zin(gettext('Het deeg ligt vast: %(aantal)s %(product)s moet je er zelf nog bij bakken.'), {
                aantal: aantal, product: product
            });
        },

        getAllOrderQtyForDay: function () {
            var sum = 0;
            for (var i = 0; i < allPids.length; i++) {
                sum += this.getOrderQtyForDay(allPids[i]);
            }
            return sum;
        },

        getAllStockQtyForDay: function () {
            var sum = 0;
            for (var i = 0; i < allPids.length; i++) {
                sum += this.getStockQtyForDay(allPids[i]);
            }
            return sum;
        },

        getAllDayTotalForDay: function () {
            return this.getAllOrderQtyForDay() + this.getAllStockQtyForDay() + this.getAllInternForDay();
        },

        // Ruimte = wat de webshop op de afhaaldag nog kan (dag-API, bulk-engine);
        // null = geen limiet. De rij rekent niets zelf.
        getRuimteForDay: function (pid) {
            if (!this.selectedDay) return null;
            var d = this._availableData[pid];
            return d && d[this.selectedDay] != null ? d[this.selectedDay] : null;
        },

        getRuimteUitleg: function (pid) {
            if (!this.selectedDay) return null;
            var d = this._ruimteUitlegData[pid];
            return d ? (d[this.selectedDay] || null) : null;
        },

        // Groen = nog ruimte, rood = vol, dikke rode rand = boven de limiet.
        ruimteClass: function (pid) {
            var ruimte = this.getRuimteForDay(pid);
            if (ruimte === null) return 'badge--empty';
            var boven = (this._bovenLimietData[pid] || {})[this.selectedDay] || 0;
            if (ruimte > 0) return 'pm-qv-ruimte--vrij';
            return boven > 0 ? 'pm-qv-ruimte--vol pm-qv-ruimte--boven' : 'pm-qv-ruimte--vol';
        }
    };
};
