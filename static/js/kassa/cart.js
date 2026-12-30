/**
 * Gedeelde kassa-mandje-kern (cart core) — Alpine-mixin.
 *
 * Gebruikt door zowel `kassaVerkoop` (Verkoop-tab) als `kassaBestelling`
 * (Nieuwe bestelling-tab): zelfde mandje (regels, qty-steppers, totalen, BTW)
 * en dezelfde generieke helpers. De consument levert een `activePriceCategory`-
 * getter (Verkoop: 'retail'; Bestelling: de prijscategorie van de klant) en
 * voegt zijn eigen flow-specifieke state/methodes toe via
 * `Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl))`
 * (behoudt getters, in tegenstelling tot Object.assign).
 *
 * BTW-weergave is display-only (subtotaal/btw uit picker-prijzen); de
 * autoritatieve berekening doet `create_order` server-side.
 *
 * Browser-baseline: Safari 14 (geen optional chaining / `??`; var i.p.v. let).
 */

window.kassaCartMixin = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    // Eén formatter voor alle bonregels: een nieuwe kost op de L2s ~0,8 ms per bedrag (C7).
    var formatter = null;
    var euro = function () {
        if (!formatter) formatter = new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' });
        return formatter;
    };

    return {
        orderLines: [],
        _qtyTeller: false,
        _qtyKaart: {},
        // Telt elke toevoeging; het mandje scrolt dan naar onderen (bon.js, bonNaarOnder).
        bonTik: 0,
        cartOpen: false, // telefoon: mandje-onderbalk uitgeklapt?
        cartStorageKey: null, // localStorage-sleutel per modus; consument zet 'm

        get orderLineCount() {
            return this.orderLines.length;
        },

        /** Som van de regeltotalen incl. btw (wat de klant betaalt). */
        get orderTotal() {
            var sum = 0;
            for (var i = 0; i < this.orderLines.length; i++) {
                sum += this.orderLines[i].unitPrice * this.orderLines[i].qty;
            }
            return sum;
        },

        /** Subtotaal excl. btw (display-only). */
        get subtotalExcl() {
            var sum = 0;
            for (var i = 0; i < this.orderLines.length; i++) {
                sum += this.orderLines[i].unitPriceExcl * this.orderLines[i].qty;
            }
            return sum;
        },

        /** Btw-bedrag = totaal incl - subtotaal excl (display-only). */
        get btwAmount() {
            return this.orderTotal - this.subtotalExcl;
        },

        /**
         * Handler voor `product-picker:add`. Payload-detail:
         *   { productId, qty, variantId, optionIds, product, variant, options, unitPrice }
         */
        addToCart: function (detail) {
            if (!detail) return;
            // Vrije verkoop (Diversen-modal): product-loze regel, eigen pad.
            if (detail.isFree) { this._addFreeToCart(detail); return; }
            if (!detail.productId || !detail.qty) return;
            // Een nieuw product na een afgeronde verkoop/bestelling start een
            // schone transactie: de succes-state (vinkje) mag niet blijven staan.
            if (this._resetIfDone) this._resetIfDone();
            var qty = detail.qty;
            var variantId = detail.variantId || null;
            var variantName = (detail.variant && detail.variant.name) || '';
            var optionIds = detail.optionIds || [];
            var optionNames = (detail.options || []).map(function (o) { return o.name; });
            // Keuzeblad (ADR-0025): keuzes met aantal; de namen ("Pistache 2x") komen mee.
            var keuzes = detail.keuzes || [];
            if (keuzes.length) optionNames = (detail.keuzeNamen || []).slice();
            var unitPrice = detail.unitPrice || 0; // incl. btw (door picker berekend)
            var unitPriceExcl = this._unitExcl(detail);
            var productName = (detail.product && detail.product.name) || '';
            var imageUrl = (detail.product && detail.product.image_url) || '';
            var customText = (detail.customText || '').trim();

            // Merge-sleutel bevat custom_text: dezelfde taart met een andere tekst
            // is een aparte regel (anders verdwijnt de tweede tekst).
            var existingIdx = this._findMatchingLineIndex(
                detail.productId, variantId, optionIds, customText, keuzes);
            if (existingIdx !== -1) {
                // Het laatst toegevoegde staat onderaan (productowner 29 nov): de bestaande regel
                // krijgt het nieuwe aantal en schuift naar onderen.
                var bestaand = this.orderLines.splice(existingIdx, 1)[0];
                bestaand.qty += qty;
                this.orderLines.push(bestaand);
            } else {
                this.orderLines.push({
                    productId: detail.productId,
                    productName: productName,
                    variantId: variantId,
                    variantName: variantName,
                    optionIds: optionIds.slice(),
                    optionNames: optionNames,
                    keuzes: keuzes.slice(),
                    keuzelijsten: (detail.product && detail.product.keuzelijsten) || [],
                    meerprijsIncl: detail.meerprijsIncl || 0,
                    customText: customText,
                    qty: qty,
                    unitPrice: unitPrice,
                    unitPriceExcl: unitPriceExcl,
                    imageUrl: imageUrl
                });
            }
            if (window.showToast) window.showToast('success', zin(gettext('%(aantal)sx %(product)s toegevoegd'), { aantal: qty, product: productName }));
            if (this.bonGekozen !== undefined) this.bonGekozen = null;
            this.bonTik += 1;
            this.saveCart();
            if (window.kassaTik) window.kassaTik.gelukt(detail.productId);
        },

        /**
         * Vrije regel uit de Diversen-modal in het mandje. Payload-detail:
         *   { isFree, freeAmount, qty, rate, presetId, vatCategoryId, description, productName }
         * Product-loos (productId null); `cartLinesPayload` stuurt de vrije velden.
         * unitPriceExcl uit het tarief (display-only; server is autoritatief).
         */
        _addFreeToCart: function (detail) {
            var amount = parseFloat(detail.freeAmount) || 0;
            var qty = detail.qty || 1;
            if (amount <= 0) return;
            if (this._resetIfDone) this._resetIfDone();
            var rate = parseFloat(detail.rate) || 0;
            var label = detail.productName || gettext('Losse verkoop');
            this.orderLines.push({
                isFree: true,
                productId: null,
                productName: label,
                // Lege optie-velden: de mandje-template doet line.optionNames.join()
                // (x-text evalueert ook bij verborgen x-show) -> shape gelijk aan productregels.
                optionIds: [],
                optionNames: [],
                qty: qty,
                unitPrice: amount,
                unitPriceExcl: rate > 0 ? amount / (1 + rate) : amount,
                freeAmount: amount,
                presetId: detail.presetId !== undefined ? detail.presetId : null,
                vatCategoryId: detail.vatCategoryId !== undefined ? detail.vatCategoryId : null,
                description: detail.description || ''
            });
            if (window.showToast) window.showToast('success', zin(gettext('%(product)s toegevoegd'), { product: label }));
            this.saveCart();
            if (window.kassaTik) window.kassaTik.gelukt(null);
        },

        incQty: function (index) {
            if (this.orderLines[index]) this.orderLines[index].qty += 1;
            this.saveCart();
        },

        decQty: function (index) {
            var line = this.orderLines[index];
            if (!line) return;
            if (line.qty <= 1) {
                this.removeOrderLine(index); // saveCart gebeurt daar
            } else {
                line.qty -= 1;
                this.saveCart();
            }
        },

        removeOrderLine: function (index) {
            this.orderLines.splice(index, 1);
            this.saveCart();
        },

        /**
         * localStorage-persistentie: mandje overleeft refresh/swipe. Aparte key
         * per modus (consument zet `cartStorageKey`). Fail-safe: corrupte data of
         * geen localStorage (private mode/quota) -> lege mand, geen crash. Safari 14.
         */
        loadCart: function () {
            if (!this.cartStorageKey) return;
            try {
                var raw = localStorage.getItem(this.cartStorageKey);
                if (!raw) return;
                var parsed = JSON.parse(raw);
                if (Array.isArray(parsed)) this.orderLines = parsed;
            } catch (e) {
                this.orderLines = [];
            }
        },

        saveCart: function () {
            if (!this.cartStorageKey) return;
            // Alpine.raw: stringify door de reactieve proxy kostte op de L2s ~1,5 ms per regel
            // (23 regels: 34 ms per tik), de kale lijst 1 ms. Zelfde JSON (handheld, 12 dec).
            var regels = window.Alpine && Alpine.raw ? Alpine.raw(this.orderLines) : this.orderLines;
            try {
                localStorage.setItem(this.cartStorageKey, JSON.stringify(regels));
            } catch (e) { /* private mode/quota: mandje werkt in-memory door */ }
        },

        clearCart: function () {
            this.orderLines = [];
            if (!this.cartStorageKey) return;
            try {
                localStorage.removeItem(this.cartStorageKey);
            } catch (e) { /* ignore */ }
        },

        /** Regeltotaal incl. btw voor weergave. */
        lineTotal: function (line) {
            return line.unitPrice * line.qty;
        },

        /**
         * Totaal aantal van productId in het mandje (voor de "3×"-badge). Elke tegel vraagt dit
         * drie keer per wijziging; één effect telt de bon één keer en de tegels lezen alleen het
         * kaartje (PLAN_KASSA_HANDHELD C7: scheelt ~1,4 ms per tegel per tik op de L2s). Het kaartje
         * wordt per product bijgewerkt, niet vervangen: dan rekent alleen de tegel van het product
         * dat veranderde opnieuw, hoeveel tegels er ook gebouwd zijn (C10a).
         */
        qtyInCart: function (productId) {
            if (!this._qtyTeller && window.Alpine && Alpine.effect) {
                this._qtyTeller = true;
                var self = this;
                Alpine.effect(function () {
                    var kaart = {};
                    var regels = self.orderLines;
                    for (var i = 0; i < regels.length; i++) {
                        kaart[regels[i].productId] = (kaart[regels[i].productId] || 0) + regels[i].qty;
                    }
                    var bestaand = Alpine.raw(self._qtyKaart);
                    for (var weg in bestaand) {
                        if (bestaand[weg] && !kaart[weg]) self._qtyKaart[weg] = 0;
                    }
                    for (var pid in kaart) {
                        if (bestaand[pid] !== kaart[pid]) self._qtyKaart[pid] = kaart[pid];
                    }
                });
            }
            if (this._qtyTeller) return this._qtyKaart[productId] || 0;
            var total = 0;
            for (var j = 0; j < this.orderLines.length; j++) {
                if (this.orderLines[j].productId === productId) total += this.orderLines[j].qty;
            }
            return total;
        },

        /** Mandje-payload voor de afreken-/bestel-endpoints. */
        cartLinesPayload: function () {
            return this.orderLines.map(function (l) {
                if (l.isFree) {
                    // Vrije regel: bedrag PER STUK + aantal; stuur alleen de gekozen tarief-bron
                    // mee (geen null-veld, anders weigert de serializer een IntegerField met null).
                    var fl = { free_amount: l.freeAmount, quantity: l.qty, description: l.description || '' };
                    if (l.presetId !== null && l.presetId !== undefined) fl.preset_id = l.presetId;
                    if (l.vatCategoryId !== null && l.vatCategoryId !== undefined) {
                        fl.vat_category_id = l.vatCategoryId;
                    }
                    return fl;
                }
                return {
                    product_id: l.variantId || l.productId,
                    quantity: l.qty,
                    // Keuzes met aantal uit het keuzeblad (ADR-0025); anders het oude id-lijstje.
                    keuzes: l.keuzes && l.keuzes.length ? l.keuzes : undefined,
                    selected_option_ids: l.keuzes && l.keuzes.length ? undefined : l.optionIds,
                    // Lege tekst valt weg (undefined); serializer valideert, service snapshot de fee.
                    custom_text: (l.customText && l.customText.trim()) || undefined
                };
            });
        },

        formatPrice: function (amount) {
            return euro().format(amount || 0);
        },

        /** Bereken de excl-btw stukprijs uit de picker-payload. */
        _unitExcl: function (detail) {
            var cat = this.activePriceCategory;
            var src = detail.variant || detail.product;
            var base = 0;
            if (src && src.prices && src.prices[cat] && src.prices[cat].excl) {
                base = parseFloat(src.prices[cat].excl) || 0;
            }
            var adj = 0;
            var opts = detail.options || [];
            for (var i = 0; i < opts.length; i++) {
                adj += parseFloat(opts[i].price_adjustment) || 0;
            }
            return base + adj;
        },

        /** Bestaande regel met identiek product+variant+optieset+tekst (volgorde-onafhankelijk). */
        _findMatchingLineIndex: function (productId, variantId, optionIds, customText, keuzes) {
            var target = (optionIds || []).slice().sort().join(',') + '|' + this._keuzeSleutel(keuzes);
            var targetText = (customText || '').trim();
            for (var i = 0; i < this.orderLines.length; i++) {
                var line = this.orderLines[i];
                if (line.productId !== productId) continue;
                if ((line.variantId || null) !== (variantId || null)) continue;
                if ((line.customText || '') !== targetText) continue;
                var lineOpts = (line.optionIds || []).slice().sort().join(',') + '|'
                    + this._keuzeSleutel(line.keuzes);
                if (lineOpts === target) return i;
            }
            return -1;
        },

        /** Volgorde-onafhankelijke sleutel van keuzes met aantal: "11x2,21x1". */
        _keuzeSleutel: function (keuzes) {
            return (keuzes || []).map(function (k) { return k.keuze_id + 'x' + k.aantal; }).sort().join(',');
        },

        /** UUID v4. crypto.randomUUID is Safari 15.4+; fallback voor Safari 14. */
        _genUuid: function () {
            if (window.crypto && typeof window.crypto.randomUUID === 'function') {
                return window.crypto.randomUUID();
            }
            return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
                var r = (Math.random() * 16) | 0;
                var v = c === 'x' ? r : ((r & 0x3) | 0x8);
                return v.toString(16);
            });
        },

        _csrf: function () {
            var m = document.cookie.match(/csrftoken=([^;]+)/);
            return m ? m[1] : '';
        },

        _errText: function (data) {
            if (data && typeof data.detail === 'string') return data.detail;
            return gettext('Er ging iets mis. Controleer en probeer opnieuw.');
        }
    };
};
