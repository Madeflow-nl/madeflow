/**
 * Kassa Upsell-sheet — Alpine factory.
 *
 * Bottom-sheet die opent op een afhaal-kaart (kassaAfhalen, afhalen.js). De
 * medewerker voegt extra artikelen toe via de gedeelde product-picker; "Klaar"
 * doet EEN POST naar /api/pickup/upsell/ met alle regels + een stabiele
 * idempotency_key (dubbelklik/netwerk-retry voegt nooit dubbel toe). Op succes
 * dispatcht het component `upsell:applied` met het server-antwoord (new_total,
 * openstaand_saldo, lines); de ouder ververst de kaart. De UI rekent nooit zelf — het
 * totaal en saldo komen uit de respons.
 *
 * Bouwt op de gedeelde mandje-kern (`window.kassaCartMixin`, cart.js) voor de
 * running-list: addToCart (dedupe-merge op product+variant+opties),
 * cartLinesPayload (de payload-vorm van de upsell-serializer), orderTotal,
 * _genUuid, _csrf, _errText. cartStorageKey blijft null -> ephemeer, geen
 * localStorage (de sheet is per-sessie, niet persistent).
 *
 * Mount (in afhalen.html, binnen de overlay):
 *   <div x-data="kassaUpsellSheet({ orderId, orderNumber, baseTotal, priceSlug })">
 *     <div x-data="productPicker({ orderId, priceCategory: priceSlug, ... })"
 *          @product-picker:add="addToCart($event.detail)">
 *       {% include "orders/_product_picker.html" %}
 *     </div>
 *   </div>
 *
 * Browser-baseline: Safari 14 (var, geen optional chaining/spread).
 */
window.kassaUpsellSheet = function (options) {
    options = options || {};
    var cart = window.kassaCartMixin();
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    var ctrl = {
        orderId: options.orderId || null,
        orderNumber: options.orderNumber || '',
        priceSlug: options.priceSlug || 'retail',
        baseTotal: parseFloat(options.baseTotal) || 0,
        // Gefactureerde order: geen upsell maar een losse bon via Verkoop.
        invoiced: !!options.invoiced,
        customerName: options.customerName || '',
        // Geen korting-tegels in de extra-artikelen-kiezer (die horen bij de order zelf).
        kortingTegels: false,

        busy: false,
        sheetError: '',
        _idempotencyKey: null,

        /** Eén key per sheet-sessie; blijft stabiel bij retry (idempotentie). */
        init: function () {
            this._idempotencyKey = this._genUuid();
        },

        // De picker (en de mixin-helper _unitExcl) leest de prijscategorie van
        // de order-klant hieruit, zodat een B2B-order ook B2B-prijzen toont.
        get activePriceCategory() {
            return this.priceSlug || 'retail';
        },

        // "Totaal wordt": het ordertotaal plus de running-list (display-only;
        // de autoritatieve waarde komt na "Klaar" uit de respons).
        get projectedTotal() {
            return this.baseTotal + this.orderTotal;
        },

        /**
         * Gefactureerd: geef de regels aan Verkoop (verkoop_losse_bon.js). Synchroon
         * event; Verkoop zet `accepted` of een `reden`. True = de sheet mag dicht.
         */
        naarLosseBon: function () {
            if (this.orderLines.length === 0) return false;
            var detail = {
                orderId: this.orderId,
                orderNumber: this.orderNumber,
                customerName: this.customerName,
                priceSlug: this.priceSlug,
                lines: this.orderLines,
                accepted: false,
                reden: ''
            };
            window.dispatchEvent(new CustomEvent('kassa:losse-bon', { detail: detail }));
            if (!detail.accepted) {
                this.sheetError = detail.reden || gettext('Verkoop kon de artikelen niet overnemen.');
                return false;
            }
            return true;
        },

        /** "Klaar": EEN POST met alle regels; respons stuurt de kaart-refresh. */
        confirm: function () {
            if (this.busy) return;
            if (this.orderLines.length === 0) {
                this.sheetError = gettext('Voeg eerst een artikel toe.');
                return;
            }
            this.busy = true;
            this.sheetError = '';
            var self = this;
            fetch('/api/pickup/upsell/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    order_id: this.orderId,
                    idempotency_key: this._idempotencyKey,
                    lines: this.cartLinesPayload()
                })
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) { self.sheetError = self._errText(res.data); return; }
                    // De ouder (kassaAfhalen) ververst de kaart uit de respons.
                    self.$dispatch('upsell:applied', {
                        order_id: res.data.order_id,
                        new_total: res.data.new_total,
                        openstaand_saldo: res.data.openstaand_saldo,
                        // lines mee zodat de kaart het toegevoegde artikel als
                        // bewerkbare/verwijderbare regel toont (ontvanger:
                        // afhalen.js onUpsellApplied; backend levert het al).
                        lines: res.data.lines
                    });
                })
                .catch(function () { self.sheetError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        }
    };

    // Mixin eerst, dan ctrl: behoud de getters als getters (Object.assign zou
    // ze platslaan). Bij naam-overlap wint ctrl.
    Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl));
    return cart;
};
