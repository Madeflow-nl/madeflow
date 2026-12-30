/*
 * Afhalen: splitsen. Zelfde venster als aan tafel (_splitsen_venster.html, zelfde
 * functienamen), maar het deel gaat mee met de afhaal-betaalwegen van afhalen.js en
 * afhalen_pin.js via ``deelBedrag``. Na een deel blijft de kaart open met de rest.
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaAfhaalSplitsenMixin = function () {
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function centen(tekst) {
        return Math.round((parseFloat(String(tekst || '0').replace(',', '.')) || 0) * 100);
    }

    return {
        splitsOpen: false,
        rekBedrag: '',
        deelBedrag: '',   // het deel dat met de volgende betaalweg meegaat ('' = alles)

        splitsTotaal: function () {
            return this.openOrder ? Math.round(this.saldo(this.openOrder) * 100) : 0;
        },

        zaalBedrag: function (waarde) { return this.euro(waarde); },

        openSplitsen: function () {
            if (!this.openOrder || this.busy) return;
            this.rekBedrag = '';
            this.splitsOpen = true;
        },

        sluitSplitsen: function () { this.splitsOpen = false; },

        splitsToets: function (toets) {
            var b = String(this.rekBedrag || '');
            if (toets === 'back') this.rekBedrag = b.slice(0, -1);
            else if (toets === ',') { if (b.indexOf(',') < 0) this.rekBedrag = (b || '0') + ','; }
            else if (!/,\d\d$/.test(b) && b.length < 8) this.rekBedrag = b + toets;
        },

        splitsRest: function () {
            return Math.max(0, this.splitsTotaal() - centen(this.rekBedrag));
        },

        splitsGeldig: function () {
            var deel = centen(this.rekBedrag);
            return deel > 0 && deel < this.splitsTotaal();
        },

        splitsBetaal: function (weg) {
            var order = this.openOrder;
            if (!this.splitsGeldig() || !order || this.busy) return;
            this.deelBedrag = (centen(this.rekBedrag) / 100).toFixed(2);
            this.splitsOpen = false;
            if (weg === 'qr') return this.startQr(order);
            if (weg === 'bitcoin') return this.startBitcoin(order);
            if (weg === 'pin') return this.payPin(order);
            if (weg === 'cadeaubon' && this.openCadeaubon) {
                // Het deel gaat als bedrag naar het bonvenster, niet mee met een betaalweg.
                var deel = this.deelBedrag;
                this.deelBedrag = '';
                return this.openCadeaubon(deel);
            }
            // Alleen contant valt hier door. Een onbekende betaalwijze boekt nooit stil als contant.
            if (weg === 'contant') return this.settleAndPickup(order, 'contant');
            this.deelBedrag = '';
        },

        /** Het deel in een payload zetten; daarna is het op. */
        metDeel: function (payload) {
            if (this.deelBedrag) payload.amount = this.deelBedrag;
            return payload;
        },

        /** Wat er nu betaald wordt: het deel, of wat openstaat. */
        teBetalenNu: function (order) {
            return this.deelBedrag ? parseFloat(this.deelBedrag) : this.saldo(order);
        },

        /** Een deel is binnen: verse lijst, kaart open, door met de rest. */
        deelBinnen: function () {
            var self = this;
            this.deelBedrag = '';
            this.step = 'idle';
            this.load();
            if (window.showToast) window.showToast('success', gettext('Deel betaald'));
            return self;
        }
    };
};
