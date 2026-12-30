// Onderbalk, mandjelade en betaalkeuze van de checkout (mobileCartDrawer).
// Eigen component naast checkout() in checkout.js; ze praten via window-events
// (zie _sticky_bar.html). Knoptekst uit checkout-payment-label.js.
document.addEventListener('alpine:init', () => {

    // Cadeaucode (checkout-gift-state.js): zelfde bedrag, telling en knop als het formulier.
    const withGift = window.CheckoutGift ? window.CheckoutGift.extendDrawer : (o) => o;
    const withPromo = window.CheckoutPromo ? window.CheckoutPromo.extendDrawer : (o) => o;  // actiecode
    const withPromoCadeau = window.CheckoutPromoCadeau ? window.CheckoutPromoCadeau.extendDrawer : (o) => o;  // deeplink
    const withDigitaal = window.CheckoutDigitaal ? window.CheckoutDigitaal.extendDrawer : (o) => o;  // recepten

    Alpine.data('mobileCartDrawer', (fulfilmentMode) => withDigitaal(withPromo(withPromoCadeau(withGift({
        items: [],
        drawerOpen: false,
        drawerDragY: 0,
        _drawerTouchStartY: 0,
        submitting: false,
        fulfilmentType: fulfilmentMode === 'delivery_only' ? 'delivery' : 'pickup',
        paymentMethod: 'mollie',
        paymentMethods: [],
        paymentConfigLoaded: false,
        paymentSheetOpen: false,
        _sheetOpener: null,
        shippingCost: 0,
        toeslag: 0,  // kleine bestelling, via fulfilment-changed (checkout-toeslag.js)
        freeShipping: false,
        subtotal: 0,
        freeShippingThreshold: null,
        minimumOrderAmount: null,
        isBoeking: false,
        openOrder: false,

        get belowMinimum() {
            return this.minimumOrderAmount !== null && this.subtotal < this.minimumOrderAmount;
        },

        get hasMultiplePaymentMethods() {
            return this.paymentMethods.length > 1;
        },

        get noPaymentMethods() {
            return this.paymentConfigLoaded && this.paymentMethods.length === 0;
        },

        get ctaLabel() {
            return CheckoutPaymentLabel.cta(this.paymentMethod, this.paymentMethods);
        },

        // Teksten van de onderbalk in de paginataal (49T013); zonder catalogus woordelijk NL.
        get aantalTekst() {
            const n = this.itemCount;
            const fmt = window.django && typeof django.ngettext === 'function'
                ? django.ngettext('%(aantal)s item', '%(aantal)s items', n)
                : (n === 1 ? '%(aantal)s item' : '%(aantal)s items');
            return fmt.replace('%(aantal)s', String(n));
        },

        get minimumTekst() {
            return CheckoutPaymentLabel.gettext('Het minimale bestelbedrag is %(bedrag)s.')
                .replace('%(bedrag)s', this.formatPrice(this.minimumOrderAmount));
        },

        get verzendTekst() {
            const gettext = CheckoutPaymentLabel.gettext;
            if (this.isBoeking) return '';
            if (this.alleenRecepten) return gettext('Gratis download');
            if (this.fulfilmentType === 'pickup') return gettext('Gratis afhalen');
            if (this.toeslag > 0) {
                return gettext('Incl. %(bedrag)s verzending en toeslag')
                    .replace('%(bedrag)s', this.formatPrice(this.shippingCost + this.toeslag));
            }
            if (this.freeShipping) return gettext('Gratis verzending');
            if (this.shippingCost > 0) {
                return gettext('Incl. %(bedrag)s verzending').replace('%(bedrag)s', this.formatPrice(this.shippingCost));
            }
            return '';
        },

        get knopTekst() {
            const gettext = CheckoutPaymentLabel.gettext;
            if (this.giftFree) return gettext('Bestel mijn broodje');
            if (this.promoGiftFree) return gettext('Bestel gratis');
            return this.hasMultiplePaymentMethods ? CheckoutPaymentLabel.kies() : this.ctaLabel;
        },

        init() {
            this.loadCart();
            window.addEventListener('open-payment-choice', () => this.openPaymentSheet());
            // Open order uit Mollie (checkout-open-order.js): mandje vast.
            window.addEventListener('open-order-stand', (e) => { this.openOrder = e.detail.open; });
        },

        loadCart() {
            try {
                this.items = JSON.parse(localStorage.getItem('cart') || '[]');
            } catch (e) {
                this.items = [];
            }
        },

        get itemCount() {
            return this.items.reduce((sum, item) => sum + item.quantity, 0);
        },

        get totalAmount() {
            // Zelfde som de samenvatting: prijs + opties + tekst-toeslag per regel.
            return this.items.reduce((sum, item) => sum + this.lineTotal(item), 0);
        },

        get displayTotal() {
            return this.totalAmount + this.shippingCost + this.toeslag;
        },

        formatPrice(amount) {
            const vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(amount));
            if (vreemd) return vreemd;
            return new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' }).format(amount);
        },

        // Prijs per stuk in de mandjelade (49T050); zonder catalogus woordelijk NL.
        stukPrijs(item) {
            const prijs = (parseFloat(item.price) || 0) + (parseFloat(item.options_total) || 0);
            return CheckoutPaymentLabel.gettext('%(prijs)s/stuk').replace('%(prijs)s', this.formatPrice(prijs));
        },

        lineTotal(item) {
            const price = parseFloat(item.price) || 0;
            const optTotal = parseFloat(item.options_total) || 0;
            const fee = parseFloat(item.custom_text_fee) || 0;
            return (price + optTotal + fee) * item.quantity;
        },

        /** Open order uit Mollie: mandje vast, lade dicht en de kaart in beeld. */
        _openOrderVast() {
            if (!this.openOrder) return false;
            this.closeDrawer();
            window.dispatchEvent(new CustomEvent('open-order-toon'));
            return true;
        },

        updateQuantity(cartKey, delta) {
            if (this._openOrderVast()) return;
            const item = this.items.find(i => (i.cart_key || String(i.product_id)) === cartKey);
            if (!item) return;
            const maxQty = item.max_available != null ? Math.min(999, item.max_available) : 999;
            const newQty = item.quantity + delta;
            if (newQty <= 0) {
                this.removeItem(cartKey);
            } else if (newQty > maxQty) {
                // Do not exceed available capacity
            } else {
                item.quantity = newQty;
                this.saveCart();
            }
        },

        removeItem(cartKey) {
            if (this._openOrderVast()) return;
            this.items = this.items.filter(i => (i.cart_key || String(i.product_id)) !== cartKey);
            this.saveCart();
            if (this.items.length === 0 && !this.giftActive) {
                this.drawerOpen = false;
                window.location.href = '/';
            }
        },

        saveCart() {
            localStorage.setItem('cart', JSON.stringify(this.items));
            window.dispatchEvent(new CustomEvent('cart-updated'));
        },

        openDrawer() {
            this.drawerOpen = true;
            document.body.style.overflow = 'hidden';
        },

        closeDrawer() {
            this.drawerDragY = 0;
            this.drawerOpen = false;
            document.body.style.overflow = '';
        },

        drawerTouchStart(e) {
            this._drawerTouchStartY = e.touches[0].clientY;
        },

        drawerTouchMove(e) {
            const diff = e.touches[0].clientY - this._drawerTouchStartY;
            if (diff > 0) {
                e.preventDefault();
                this.drawerDragY = diff;
            }
        },

        drawerTouchEnd() {
            if (this.drawerDragY > 80) {
                this.closeDrawer();
            } else {
                this.drawerDragY = 0;
            }
        },

        openPaymentSheet() {
            // Open order uit Mollie: betalen = verder met die order (checkout-open-order.js),
            // geen formuliercheck en geen nieuwe order.
            if (this.openOrder) {
                window.dispatchEvent(new CustomEvent('open-order-verder'));
                return;
            }
            // Eerst valideren, net als de desktop-knop. Het formulier-component
            // roept proceed() alleen als alles is ingevuld; anders markeert het de
            // lege velden en scrollt ernaartoe. Zo opent de betaalkeuze (of start
            // de betaling) nooit met een onvolledig formulier. DOM-events dispatchen
            // synchroon, dus `complete` is gezet zodra dispatchEvent terugkeert.
            let complete = false;
            window.dispatchEvent(new CustomEvent('checkout-attempt-complete', {
                detail: { proceed: () => { complete = true; } },
            }));
            if (!complete) return;
            if (!this.paymentConfigLoaded || this.noPaymentMethods) return;
            if (!this.hasMultiplePaymentMethods) {
                this.confirmPayment();
                return;
            }
            this._sheetOpener = document.activeElement;
            this.paymentSheetOpen = true;
            document.body.style.overflow = 'hidden';
            // Na de fade-in (dialoog vanaf 1001 px is tot dan visibility:hidden en niet focusbaar).
            setTimeout(() => document.getElementById('checkout-submit')?.focus(), 60);
        },

        closePaymentSheet() {
            const wasOpen = this.paymentSheetOpen;
            this.paymentSheetOpen = false;
            document.body.style.overflow = '';
            if (wasOpen && this._sheetOpener && typeof this._sheetOpener.focus === 'function') {
                this._sheetOpener.focus();
            }
            this._sheetOpener = null;
        },

        selectPaymentMethod(method) {
            this.paymentMethod = method;
            window.dispatchEvent(new CustomEvent('payment-method-changed', { detail: { method } }));
        },

        // Eén eindactie: vraag het formulier om de bestelling te plaatsen. Geen
        // DOM-selector meer, dus een extra knop kan hier nooit per ongeluk op lijken.
        confirmPayment() {
            if (this.submitting) return;
            this.closePaymentSheet();
            window.dispatchEvent(new CustomEvent('checkout-confirm'));
        }
    })))));

});
