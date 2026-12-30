/**
 * Kassa Geschiedenis-controller: Alpine factory (retour en factuur sturen als acties).
 *
 * Toont de winkelorders van de afgelopen week (kassa-verkopen + afgehaalde
 * voorbestellingen) via order_list_api?filter=geschiedenis. period=all +
 * show_all=true zijn nodig zodat dateloze counter-orders en in het verleden
 * opgehaalde voorbestellingen niet door het standaard-datumvenster wegvallen.
 * Op datum gegroepeerd, nieuwste boven (de API levert al gesorteerd).
 * Retour volgt in COMMIT_4.
 *
 * Browser-baseline: Safari 14 (var, geen optional chaining, geen spread).
 */
window.kassaGeschiedenis = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var pgettext = window.django && typeof django.pgettext === 'function'
        ? django.pgettext
        : function (c, s) { return s; };
    // Datum in de paginataal, zoals CalendarUtils (calendar-utils.js): NL blijft nl-NL.
    var datumTaal = function () {
        var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
        if (taal.indexOf('nl') === 0) return 'nl-NL';
        return taal === 'en' ? 'en-GB' : taal;
    };

    var ctl = {
        orders: [],
        loading: false,
        loadError: '',
        expandedId: null,

        // ── Retour (COMMIT_4b) ────────────────────────────────
        retourOrder: null,
        retourReden: '',
        retourMethode: 'contant',
        retourBusy: false,
        retourError: '',

        init: function () {
            var self = this;
            // De vanilla tab-switch (shell.html) seint dat de Geschiedenis-tab geopend is; dan laden
            // of verversen. Alleen daar: het paneel start pas bij het eerste openen (handheld C10f).
            window.addEventListener('kassa:geschiedenis-show', function () { self.load(); });
        },

        get filteredOrders() {
            // Gedeelde zoek-staat (één zoekbalk in de Orders-balk, shell.html).
            var q = (this.$store.kassaOrders.search || '').trim().toLowerCase();
            if (!q) return this.orders;
            return this.orders.filter(function (o) {
                return (o.order_number || '').toLowerCase().indexOf(q) !== -1 ||
                    (o.customer_name || '').toLowerCase().indexOf(q) !== -1;
            });
        },

        // Groepeer op gebeurtenis-datum (pickup_date of order_date). De API
        // levert al nieuwste-boven, dus de groep-volgorde volgt vanzelf.
        get groupedOrders() {
            var groups = [];
            var byLabel = {};
            var list = this.filteredOrders;
            for (var i = 0; i < list.length; i++) {
                var o = list[i];
                var iso = o.pickup_date || o.order_date_iso || '';
                var label = this.dayLabel(iso);
                if (!byLabel[label]) {
                    byLabel[label] = { label: label, orders: [] };
                    groups.push(byLabel[label]);
                }
                byLabel[label].orders.push(o);
            }
            return groups;
        },

        load: function () {
            this.loading = true;
            this.loadError = '';
            var self = this;
            fetch('/orders/api/list/?filter=geschiedenis&period=all&show_all=true&limit=200', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    if (!data) { self.loadError = gettext('Geschiedenis kon niet geladen worden.'); return; }
                    self.orders = data.items || [];
                })
                .catch(function () { self.loadError = gettext('Netwerkfout bij laden.'); })
                .finally(function () { self.loading = false; });
        },

        // ── Display-helpers ───────────────────────────────────
        euro: function (v) {
            return new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' }).format(parseFloat(v) || 0);
        },

        dayLabel: function (iso) {
            if (!iso) return gettext('Onbekend');
            var today = new Date();
            today.setHours(0, 0, 0, 0);
            var d = new Date(iso + 'T00:00:00');
            var diff = Math.round((today.getTime() - d.getTime()) / 86400000);
            if (diff === 0) return gettext('Vandaag');
            if (diff === 1) return gettext('Gisteren');
            return d.toLocaleDateString(datumTaal(), { weekday: 'short', day: 'numeric', month: 'short' });
        },

        typeLabel: function (order) {
            return order.created_via === 'kassa' ? gettext('Kassa-verkoop') : gettext('Afgehaalde bestelling');
        },

        histSub: function (order) {
            var parts = [this.typeLabel(order)];
            var t = order.created_via === 'kassa'
                ? order.order_time
                : (order.pickup_time || order.order_time);
            if (t) parts.push(t);
            return parts.join(' · ');
        },

        payLabel: function (order) {
            var m = order.payment_method || '';
            // Mollie aan de balie = de echte methode volgens Mollie (iDEAL, Creditcard, ...),
            // door de server meegegeven; onbekend = "Online betaling". Mollie via de webshop
            // = online betaald. Onderscheid op created_via.
            if (m === 'mollie' && order.created_via === 'kassa') {
                return order.online_betaalwijze || gettext('Online betaling');
            }
            if (m === 'mollie') return gettext('Online');
            if (m === 'pin') return pgettext('betaalknop', 'Pin');
            if (m === 'contant' || m === 'cod') return gettext('Contant');
            if (m === 'on_account') return gettext('Op rekening');
            if (m === 'cadeaubon') return gettext('Cadeaubon');
            return order.payment_paid ? gettext('Betaald') : '';
        },

        payBadgeClass: function (order) {
            return order.payment_paid ? 'is-ok' : 'is-due';
        },

        // Klik op een kaart = open/dicht klappen om de inhoud (regels) te tonen.
        // Geldt voor elke verkoop; retour zit als knop in de opengeklapte inhoud.
        toggle: function (order) {
            this.expandedId = this.expandedId === order.id ? null : order.id;
        },

        // ── Retour (COMMIT_4b) ────────────────────────────────
        // Alleen directe kassa-verkopen, niet geretourneerd en niet gefactureerd.
        isReturnable: function (order) {
            // Gefactureerd: retour loopt via een creditfactuur in de backoffice.
            return order.created_via === 'kassa' && order.status !== 'refunded' &&
                !order.is_invoiced && !order._factuur;
        },

        mollieAvailable: function (order) {
            return !!order && order.payment_method === 'mollie';
        },

        /** Wat er van deze verkoop met een cadeaubon betaald is: dat gaat terug op de bon. */
        retourOpBon: function (order) {
            var delen = (order && order.betalingen) || [];
            var som = 0;
            for (var i = 0; i < delen.length; i++) {
                if (delen[i].soort === 'cadeaubon') som += Math.round(parseFloat(delen[i].bedrag) * 100);
            }
            return som / 100;
        },

        /** Wat er contant uit de kassalade teruggaat: het totaal min het bondeel. */
        retourContant: function (order) {
            var totaal = Math.round(parseFloat((order && order.total) || '0') * 100);
            return Math.max(0, totaal - Math.round(this.retourOpBon(order) * 100)) / 100;
        },

        openRetour: function (order) {
            if (!this.isReturnable(order)) return;
            this.retourOrder = order;
            this.retourReden = '';
            this.retourMethode = 'contant';
            this.retourError = '';
        },

        closeRetour: function () {
            this.retourOrder = null;
            this.retourError = '';
        },

        canRetour: function () {
            return this.retourReden.trim().length > 0;
        },

        confirmRetour: function () {
            if (this.retourBusy || !this.canRetour() || !this.retourOrder) return;
            this.retourBusy = true;
            this.retourError = '';
            var self = this;
            var order = this.retourOrder;
            fetch('/api/retour/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    order_id: order.id,
                    reden: this.retourReden,
                    refund_methode: this.retourMethode
                })
            })
                .then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!res.ok) { self.retourError = self._errText(res.data); return; }
                    order.status = 'refunded'; // de kaart toont nu de Geretourneerd-badge
                    self.closeRetour();
                })
                .catch(function () { self.retourError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.retourBusy = false; });
        },

        _csrf: function () {
            var m = document.cookie.match(/csrftoken=([^;]+)/);
            return m ? m[1] : '';
        },

        _errText: function (data) {
            var d = data && data.detail;
            if (typeof d === 'string') return d;
            // Serializer-fouten per veld: toon de eerste melding.
            if (d && typeof d === 'object') {
                for (var key in d) {
                    if (Object.prototype.hasOwnProperty.call(d, key)) {
                        var v = d[key];
                        return Array.isArray(v) ? String(v[0]) : String(v);
                    }
                }
            }
            return gettext('Er ging iets mis. Controleer en probeer opnieuw.');
        }
    };
    // De code van een verkochte cadeaubon terugvinden (cadeaubon.js): alleen het tonen.
    if (window.kassaCadeaubonMixin) {
        var bon = window.kassaCadeaubonMixin();
        ctl.bonVerkocht = [];
        ctl.bonVerkochtOrder = null;
        ctl.bonToonVerkocht = bon.bonToonVerkocht;
        ctl.sluitBonVerkocht = bon.sluitBonVerkocht;
        ctl.bonEuroTekst = bon.bonEuroTekst;
    }
    // Factuur sturen (geschiedenis_factuur.js, eerder geladen in shell.html).
    return Object.assign(ctl, window.kassaGeschiedenisFactuur());
};
