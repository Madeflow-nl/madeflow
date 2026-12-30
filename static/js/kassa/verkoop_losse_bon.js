/*
 * Kassa Verkoop: de losse bon (extra's bij een gefactureerde afhaalbestelling).
 *
 * Een gefactureerde afhaalorder verandert nooit meer. De upsell-sheet op Afhalen
 * stuurt de gekozen artikelen daarom met `kassa:losse-bon` naar Verkoop; hier
 * landen ze in het mandje, met een klant-balk erboven. Elk betaalpad stuurt dan
 * `extra_bij_order_id` mee en de server maakt de bon op naam van die klant,
 * tegen diens prijs (docs/features/kassa-upsell-gefactureerd.md).
 *
 * Veiligheid: de markering verdwijnt zodra het mandje leeg raakt (afgerekend,
 * geleegd of laatste regel weg). Anders zou de volgende, gewone verkoop ook op
 * die klant komen.
 *
 * Wordt net als de zaal-mixins in window.kassaVerkoop gemerged, dus `this` is
 * het Verkoop-component. Safari 14-safe: var, geen ?./spread/destructuring.
 */
window.kassaLosseBonMixin = function () {
    var KEY = 'kassa_verkoop_losse_bon';
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    return {
        losseBon: null, // { orderId, orderNumber, customerName, priceSlug }

        /** Vanuit init(): markering herstellen (refresh) en de overdracht volgen. */
        initLosseBon: function () {
            var self = this;
            try {
                var raw = localStorage.getItem(KEY);
                this.losseBon = raw ? JSON.parse(raw) : null;
            } catch (e) {
                this.losseBon = null;
            }
            if (this.orderLines.length === 0) this._wisLosseBon();
            this.$watch('orderLines.length', function (n) {
                if (n === 0) self._wisLosseBon();
            });
            window.addEventListener('kassa:losse-bon', function (ev) {
                self._ontvangLosseBon(ev.detail);
            });
        },

        /**
         * Neem de artikelen over. Synchroon: de afzender leest `detail.accepted`
         * en `detail.reden` direct na het dispatchen.
         */
        _ontvangLosseBon: function (detail) {
            if (!detail || !detail.lines || detail.lines.length === 0) return;
            if (this.zaalActief) {
                detail.reden = gettext('Er staat een tafel open. Sluit die eerst.');
                return;
            }
            if (this.orderLines.length > 0 || this.checkoutStep !== 'cart') {
                detail.reden = gettext('Er staat nog een verkoop open. Reken die eerst af of maak hem leeg.');
                return;
            }
            this.losseBon = {
                orderId: detail.orderId,
                orderNumber: detail.orderNumber || '',
                customerName: detail.customerName || '',
                priceSlug: detail.priceSlug || 'retail'
            };
            try {
                localStorage.setItem(KEY, JSON.stringify(this.losseBon));
            } catch (e) { /* private mode: werkt in-memory door */ }
            this.orderLines = JSON.parse(JSON.stringify(detail.lines));
            this.saveCart();
            detail.accepted = true;
            window.dispatchEvent(new CustomEvent('kassa:ga-naar-kassa'));
        },

        /** Kruisje op de klant-balk: de losse bon gaat niet door, mandje leeg. */
        annuleerLosseBon: function () {
            this.clearCart(); // de watcher wist de markering
        },

        /** Voeg `extra_bij_order_id` toe aan een betaal-payload als er een losse bon loopt. */
        metLosseBon: function (payload) {
            if (this.losseBon && this.losseBon.orderId) {
                payload.extra_bij_order_id = this.losseBon.orderId;
            }
            return payload;
        },

        _wisLosseBon: function () {
            this.losseBon = null;
            try {
                localStorage.removeItem(KEY);
            } catch (e) { /* ignore */ }
        }
    };
};
