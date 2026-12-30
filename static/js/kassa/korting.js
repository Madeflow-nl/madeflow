/*
 * Kassa: korting op de verkoop (PLAN_KASSA_ACTIECODES, docs/features/actiecodes.md "Kassa").
 *
 * Twee tegels naast "Diversen" in de productkiezer: "Korting" (handmatig, euro of procent)
 * en "Code" (actiecode of waardebon). Eén korting per verkoop. De kassa rekent alleen voor
 * de weergave; elk betaalpad stuurt soort + getal of de code mee (`metKorting`) en de
 * server rekent het echte bedrag. Een code toetst de server vooraf (/api/korting/quote/).
 *
 * Wordt net als de losse-bon-mixin in window.kassaVerkoop gemerged, dus `this` is het
 * Verkoop-component. De tegels in de (geneste) picker lezen `$data.kortingTegels`, zodat
 * ze alleen op de kassa verschijnen. Safari 14-safe: var, geen ?./spread/destructuring.
 */
window.kassaKortingMixin = function () {
    var QUOTE_URL = '/api/korting/quote/';
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    function centen(bedrag) {
        return Math.round(Number(bedrag || 0) * 100);
    }

    return {
        kortingTegels: true,
        korting: null, // { soort, waarde, code, email, label, bedrag, melding }
        kortingModal: '', // '' | 'handmatig' | 'code'
        kmSoort: 'pct',
        kmStr: '',
        kcCode: '',
        kcEmail: '',
        kcBezig: false,
        kcMelding: '',
        kortingOnline: true,
        kortingFout: '', // weigering van de server (Afhalen: direct toepassen)
        _kcTimer: null,

        /** Opslag per scherm (Verkoop en Bestelling hebben elk hun eigen mandje). */
        _kortingKey: function () {
            return (this.cartStorageKey || 'kassa') + '_korting';
        },

        /** Vanuit init(): korting herstellen (refresh), online/offline en mandje volgen. */
        initKorting: function () {
            var self = this;
            try {
                var raw = localStorage.getItem(this._kortingKey());
                this.korting = raw ? JSON.parse(raw) : null;
            } catch (e) {
                this.korting = null;
            }
            if (this.orderLines.length === 0) this.wisKorting();
            this.kortingOnline = navigator.onLine !== false;
            window.addEventListener('online', function () { self.kortingOnline = true; });
            window.addEventListener('offline', function () { self.kortingOnline = false; });
            this.$watch('orderLines', function () {
                if (self.orderLines.length === 0) { self.wisKorting(); return; }
                if (self.korting && self.korting.soort === 'code') self._herQuote();
            });
        },

        // ── Bedragen (alleen weergave; de server rekent het echte bedrag) ──

        /** Mandbedrag in centen vóór korting (product- en vrije regels, incl. btw). */
        _mandCenten: function () {
            var sum = 0;
            for (var i = 0; i < this.orderLines.length; i++) {
                sum += centen(this.orderLines[i].unitPrice) * this.orderLines[i].qty;
            }
            return sum;
        },

        _kortingCenten: function (soort, waarde, mand) {
            if (soort === 'pct') return Math.min(Math.round(mand * Number(waarde) / 100), mand);
            return Math.min(centen(waarde), mand);
        },

        /** Kortingsbedrag in euro voor de huidige korting; nooit meer dan het mandje. */
        get kortingBedrag() {
            if (!this.korting) return 0;
            var mand = this._mandCenten();
            if (this.korting.soort === 'code') {
                // Sats-code: de korting geldt alleen als de klant met bitcoin betaalt.
                if (this.korting.kind === 'sats' && this.selectedMethod !== 'bitcoin') return 0;
                return Math.min(centen(this.korting.bedrag), mand) / 100;
            }
            return this._kortingCenten(this.korting.soort, this.korting.waarde, mand) / 100;
        },

        /** Totaal incl. btw na korting: wat de klant betaalt. */
        get orderTotal() {
            return Math.max(this._mandCenten() / 100 - this.kortingBedrag, 0);
        },

        /** Subtotaal excl. btw, naar rato gekort (display-only, zoals de server per regel). */
        get subtotalExcl() {
            var excl = 0;
            for (var i = 0; i < this.orderLines.length; i++) {
                excl += this.orderLines[i].unitPriceExcl * this.orderLines[i].qty;
            }
            var mand = this._mandCenten() / 100;
            return mand > 0 ? excl * (this.orderTotal / mand) : excl;
        },

        get kortingTegelAan() {
            return !this.korting && this.orderLines.length > 0 && !this.zaalActief;
        },

        get codeTegelAan() {
            return this.kortingTegelAan && this.kortingOnline;
        },

        get codeTegelUitleg() {
            if (this.korting) return gettext('Er staat al een korting op deze verkoop.');
            if (this.orderLines.length === 0) return gettext('Voeg eerst iets toe.');
            if (!this.kortingOnline) return gettext('Een actiecode kan alleen als de kassa online is.');
            return '';
        },

        /** Voegt de korting toe aan een betaal-payload (soort + getal of code, nooit een bedrag). */
        metKorting: function (payload) {
            if (!this.korting) return payload;
            if (this.korting.soort === 'code') {
                payload.korting = { soort: 'code', code: this.korting.code, email: this.korting.email || '' };
            } else {
                payload.korting = { soort: this.korting.soort, waarde: Number(this.korting.waarde).toFixed(2) };
            }
            return payload;
        },

        /** Mag deze verkoop in de offline-wachtrij? Een code niet (alleen de server weet of hij geldt). */
        kortingMagOffline: function () {
            return !(this.korting && this.korting.soort === 'code');
        },

        // ── Modal en blad ──

        openKorting: function (soort) {
            if (soort === 'code' ? !this.codeTegelAan : !this.kortingTegelAan) return;
            this.kortingModal = soort;
            this.kmSoort = 'pct';
            this.kmStr = '';
            this.kcCode = '';
            this.kcEmail = '';
            this.kcMelding = '';
            this.kortingFout = '';
        },

        sluitKorting: function () {
            this.kortingModal = '';
            this.kcBezig = false;
        },

        kmKies: function (soort) {
            this.kmSoort = soort;
            this.kmStr = '';
        },

        kmSnel: function (pct) {
            this.kmSoort = 'pct';
            this.kmStr = String(pct);
        },

        /** Numpad zoals Diversen: cijfers, één komma, hooguit twee decimalen. */
        kmKey: function (k) {
            var s = this.kmStr;
            if (k === 'back') { this.kmStr = s.slice(0, -1); return; }
            if (k === ',') { if (s.indexOf(',') === -1) this.kmStr = (s || '0') + ','; return; }
            var komma = s.indexOf(',');
            if (komma !== -1 && s.length - komma > 2) return;
            if (s === '0') s = '';
            if (s.length >= 7) return;
            this.kmStr = s + k;
        },

        get kmWaarde() {
            var n = parseFloat((this.kmStr || '').replace(',', '.'));
            return isNaN(n) ? 0 : n;
        },

        get kmFout() {
            if (this.kmStr === '') return '';
            if (this.kmWaarde <= 0) return gettext('Vul een korting groter dan nul in.');
            if (this.kmSoort === 'pct' && this.kmWaarde > 100) return gettext('Een korting is hooguit 100%.');
            return '';
        },

        get kmGeldig() {
            return this.kmWaarde > 0 && !this.kmFout;
        },

        get kmWeergave() {
            var s = this.kmStr || '0';
            return this.kmSoort === 'pct' ? s + ' %' : '€ ' + s;
        },

        /** "= − € 2,18 van € 21,75", met een melding als het bedrag wordt afgetopt. */
        get kmVoorbeeld() {
            if (!this.kmGeldig) return '';
            var mand = this._mandCenten();
            var af = this._kortingCenten(this.kmSoort, this.kmWaarde, mand);
            var tekst = zin(gettext('= − %(korting)s van %(mand)s'), {
                korting: this.formatPrice(af / 100),
                mand: this.formatPrice(mand / 100)
            });
            if (this.kmSoort === 'eur' && centen(this.kmWaarde) > mand) {
                tekst += ' ' + zin(gettext('(korting is hooguit %(bedrag)s)'), { bedrag: this.formatPrice(mand / 100) });
            }
            return tekst;
        },

        kmToepassen: function () {
            if (!this.kmGeldig) return;
            var waarde = Math.round(this.kmWaarde * 100) / 100;
            var label = this.kmSoort === 'pct'
                ? zin(gettext('Korting %(percentage)s'), { percentage: String(waarde).replace('.', ',') + '%' })
                : gettext('Korting');
            this._zetKorting({ soort: this.kmSoort, waarde: waarde, label: label });
            this.sluitKorting();
        },

        /** Code toetsen bij de server; bij "toegepast" komt hij als regel in het mandje. */
        kcToepassen: function () {
            var code = (this.kcCode || '').trim().toUpperCase();
            if (!code || this.kcBezig) return;
            var self = this;
            this.kcBezig = true;
            this.kcMelding = '';
            this._quote(code, this.kcEmail).then(function (res) {
                if (!res.ok) {
                    self.kcMelding = self._errText ? self._errText(res.data) : gettext('Dat lukte niet.');
                    return;
                }
                if (res.data.status === 'cadeaubon' && self.openCadeaubonMetCode) {
                    // Een cadeaubon is een betaalmiddel: door naar het bonvenster.
                    self.openCadeaubonMetCode(code);
                    return;
                }
                if (res.data.status !== 'toegepast') {
                    self.kcMelding = res.data.message || gettext('Deze code kennen we niet.');
                    return;
                }
                self._zetKorting(self._codeKorting(res.data, self.kcEmail));
                self.sluitKorting();
            }).catch(function () {
                self.kcMelding = gettext('Geen verbinding. Probeer het opnieuw.');
            }).finally(function () { self.kcBezig = false; });
        },

        _codeKorting: function (data, email) {
            var label = data.kind === 'product'
                ? (data.product
                    ? zin(gettext('Cadeau %(code)s: %(product)s'), { code: data.code, product: data.product })
                    : zin(gettext('Cadeau %(code)s'), { code: data.code }))
                : zin(gettext('Actiekorting %(code)s'), { code: data.code });
            var sats = data.kind === 'sats';
            return {
                soort: 'code',
                code: data.code,
                kind: data.kind || '',
                email: (email || '').trim(),
                label: label,
                bedrag: parseFloat(data.discount || '0'),
                melding: sats ? gettext('Geldt alleen bij betalen met bitcoin.') : ''
            };
        },

        _quote: function (code, email) {
            return fetch(QUOTE_URL, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    code: code,
                    lines: this.cartLinesPayload(),
                    // Bitcoin: dan geeft ook een sats-code zijn bedrag; euro/procent gelden toch altijd.
                    payment_method: 'bitcoin',
                    email: (email || '').trim(),
                    price_category: this.activePriceCategory || 'retail',
                    customer_id: this.selectedCustomer ? this.selectedCustomer.id : null
                })
            }).then(function (r) {
                return r.json().then(function (d) { return { ok: r.ok, data: d }; });
            });
        },

        /** Mandje gewijzigd: de code opnieuw toetsen (debounce, zoals de webshop). */
        _herQuote: function () {
            var self = this;
            if (this._kcTimer) clearTimeout(this._kcTimer);
            this._kcTimer = setTimeout(function () {
                if (!self.korting || self.korting.soort !== 'code') return;
                var huidig = self.korting;
                self._quote(huidig.code, huidig.email).then(function (res) {
                    if (!self.korting || self.korting.code !== huidig.code) return;
                    if (res.ok && res.data.status === 'toegepast') {
                        self._zetKorting(self._codeKorting(res.data, huidig.email));
                    } else {
                        var k = Object.assign({}, huidig, { bedrag: 0, melding: (res.data && res.data.message) || '' });
                        self._zetKorting(k);
                    }
                }).catch(function () { /* offline: de server toetst bij afrekenen */ });
            }, 400);
        },

        _zetKorting: function (k) {
            this.korting = k;
            try { localStorage.setItem(this._kortingKey(), JSON.stringify(k)); } catch (e) { /* privémodus */ }
        },

        wisKorting: function () {
            this.korting = null;
            try { localStorage.removeItem(this._kortingKey()); } catch (e) { /* privémodus */ }
        }
    };
};
