/*
 * Kassa Afhalen: korting of actiecode op een onbetaalde afhaal-order (PLAN_KASSA_ACTIECODES).
 *
 * Hergebruikt de modal en het numpad van korting.js, maar past direct toe op de bestaande
 * order via /api/pickup/korting/ (geen mandje). De server rekent en weigert als er al iets
 * betaald is of al een korting op staat; zijn respons (new_total, openstaand_saldo, lines)
 * is leidend, zoals bij /api/pickup/edit-lines/.
 *
 * Wordt in window.kassaAfhalen gemerged, na kassaKortingMixin. Safari 14-safe.
 */
window.kassaAfhaalKortingMixin = function () {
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
        /** De modal (korting.js) toont bedragen met formatPrice; Afhalen heet dat euro(). */
        formatPrice: function (bedrag) {
            return this.euro(bedrag);
        },

        /** Voorbeeld rekent over het totaal van de open order (de "mand" op Afhalen). */
        _mandCenten: function () {
            return this.openOrder ? centen(this.openOrder.total) : 0;
        },

        /** Alleen op een order waar nog niets op betaald is (besluit 6) en zonder korting. */
        get kortingTegelAan() {
            var o = this.openOrder;
            if (!o || o.is_invoiced || o._korting || o.heeft_korting) return false;
            return centen(this.saldo(o)) >= centen(o.total) && centen(o.total) > 0;
        },

        get codeTegelAan() {
            return this.kortingTegelAan && navigator.onLine !== false;
        },

        get codeTegelUitleg() {
            if (!this.kortingTegelAan) return gettext('Korting kan alleen op een onbetaalde afhaal-order.');
            if (navigator.onLine === false) return gettext('Een actiecode kan alleen als de kassa online is.');
            return '';
        },

        kmToepassen: function () {
            if (!this.kmGeldig) return;
            var waarde = (Math.round(this.kmWaarde * 100) / 100).toFixed(2);
            var label = this.kmSoort === 'pct'
                ? zin(gettext('Korting %(percentage)s'), { percentage: waarde.replace('.', ',').replace(',00', '') + '%' })
                : gettext('Korting');
            this._zetAfhaalKorting({ soort: this.kmSoort, waarde: waarde }, label);
        },

        kcToepassen: function () {
            var code = (this.kcCode || '').trim().toUpperCase();
            if (!code) return;
            this._zetAfhaalKorting(
                { soort: 'code', code: code, email: (this.kcEmail || '').trim() },
                zin(gettext('Actiekorting %(code)s'), { code: code })
            );
        },

        _zetAfhaalKorting: function (korting, label) {
            var order = this.openOrder;
            if (!order || this.kcBezig) return;
            var self = this;
            this.kcBezig = true;
            this.kortingFout = '';
            this.kcMelding = '';
            fetch('/api/pickup/korting/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({ order_id: order.id, korting: korting })
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) {
                        var tekst = self._errText(res.data);
                        self.kortingFout = tekst;
                        self.kcMelding = tekst;
                        return;
                    }
                    if (order._origTotal === undefined || order._origTotal === null) {
                        order._origTotal = order.total;
                    }
                    order.lines = res.data.lines;
                    order.total = res.data.new_total;
                    order.openstaand_saldo = res.data.openstaand_saldo;
                    order.terug_saldo = res.data.terug_saldo;
                    order._korting = label;
                    self.sluitKorting();
                })
                .catch(function () {
                    self.kortingFout = gettext('Geen verbinding. Probeer het opnieuw.');
                    self.kcMelding = self.kortingFout;
                })
                .finally(function () { self.kcBezig = false; });
        }
    };
};
