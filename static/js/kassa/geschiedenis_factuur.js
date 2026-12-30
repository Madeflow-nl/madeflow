/**
 * Kassa Geschiedenis: "Factuur sturen" (mixin voor kassaGeschiedenis).
 *
 * Opent een sheet met e-mail, naam en adres, voorgevuld via
 * GET /api/factuur/<id>/. Versturen via POST /api/factuur/; de server maakt de
 * factuur (bij een betaalde order direct betaald, zonder betaallink) en mailt hem.
 * Heeft de order al een factuur, dan stuurt de sheet die opnieuw.
 *
 * Geen getters: de factory voegt dit samen met Object.assign.
 * Browser-baseline: Safari 14 (var, geen optional chaining, geen spread).
 */
window.kassaGeschiedenisFactuur = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    return {
        factuurOrder: null,
        factuurInfo: null,
        factuurLaden: false,
        factuurBusy: false,
        factuurError: '',
        factuurForm: { email: '', naam: '', adres: '', postcode: '', plaats: '' },

        kanFactuur: function (order) {
            return order.status === 'completed';
        },

        factuurKnopTekst: function (order) {
            return (order.is_invoiced || order._factuur)
                ? gettext('Factuur opnieuw sturen')
                : gettext('Factuur sturen');
        },

        openFactuur: function (order) {
            if (!this.kanFactuur(order)) return;
            this.factuurOrder = order;
            this.factuurInfo = null;
            this.factuurError = '';
            this.factuurForm = { email: '', naam: '', adres: '', postcode: '', plaats: '' };
            this.factuurLaden = true;
            var self = this;
            // Alleen het antwoord voor de order die nu open staat telt: een laat
            // antwoord van een eerder geopende order mag de velden niet vullen.
            var actueel = function () { return self.factuurOrder && self.factuurOrder.id === order.id; };
            fetch('/api/factuur/' + order.id + '/', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!actueel()) return;
                    if (!res.ok) { self.factuurError = self._errText(res.data); return; }
                    var d = res.data;
                    self.factuurInfo = d;
                    self.factuurForm = {
                        email: d.email || '', naam: d.naam || '', adres: d.adres || '',
                        postcode: d.postcode || '', plaats: d.plaats || ''
                    };
                })
                .catch(function () { if (actueel()) self.factuurError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { if (actueel()) self.factuurLaden = false; });
        },

        closeFactuur: function () {
            this.factuurOrder = null;
            this.factuurError = '';
        },

        heeftFactuur: function () {
            return !!(this.factuurInfo && this.factuurInfo.invoice_number);
        },

        kanFactuurSturen: function () {
            if (this.factuurLaden || !this.factuurInfo) return false;
            if (this.heeftFactuur()) return true;
            return this.factuurForm.email.trim().length > 0 && this.factuurForm.naam.trim().length > 0;
        },

        stuurFactuur: function () {
            if (this.factuurBusy || !this.kanFactuurSturen() || !this.factuurOrder) return;
            this.factuurBusy = true;
            this.factuurError = '';
            var self = this;
            var order = this.factuurOrder;
            var f = this.factuurForm;
            fetch('/api/factuur/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    order_id: order.id, email: f.email.trim(), naam: f.naam.trim(),
                    adres: f.adres.trim(), postcode: f.postcode.trim(), plaats: f.plaats.trim()
                })
            })
                .then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!res.ok) { self.factuurError = self._errText(res.data); return; }
                    order.is_invoiced = true;
                    order._factuur = {
                        nummer: res.data.invoice_number,
                        email: res.data.email,
                        verstuurd: res.data.verstuurd
                    };
                    self.closeFactuur();
                })
                .catch(function () { self.factuurError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.factuurBusy = false; });
        },

        factuurRegel: function (order) {
            var f = order._factuur;
            if (!f) return '';
            if (!f.verstuurd) {
                return zin(gettext('Factuur %(nummer)s gemaakt, maar de mail is niet verstuurd.'), { nummer: f.nummer });
            }
            return zin(gettext('Factuur %(nummer)s verstuurd naar %(email)s'), { nummer: f.nummer, email: f.email });
        }
    };
};
