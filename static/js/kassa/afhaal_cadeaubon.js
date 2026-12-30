/*
 * Afhalen: het venster Cadeaubon op een afhaalbestelling. Zelfde venster en zelfde regels als
 * aan de toonbank (cadeaubon.js); alleen de haken wijzen naar de open afhaalbestelling
 * (order_id) in plaats van naar een tafel of balierekening. Dekt de bon alles, dan is de
 * bestelling afgehaald; anders blijft de kaart open met de rest, zoals na een deel bij Splitsen.
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaAfhaalCadeaubonMixin = function () {
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    return {
        _bonKanOpen: function () {
            return !!this.openOrder && !this.busy;
        },

        bonTeBetalen: function () {
            return this.openOrder ? Math.round(this.saldo(this.openOrder) * 100) : 0;
        },

        _bonDoel: function (vraag) {
            if (this.openOrder) vraag.order_id = this.openOrder.id;
            return vraag;
        },

        _bonPost: function (url, body) {
            return fetch(url, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify(body)
            }).then(function (r) {
                return r.json().then(function (d) { return { ok: r.ok, data: d }; });
            });
        },

        _bonInwissel: function (code, bedrag) {
            if (!this.openOrder) return Promise.resolve(null);
            return this._bonPost('/api/cadeaubon/inwisselen/', {
                order_id: this.openOrder.id, code: code, amount: bedrag
            });
        },

        _bonIngewisseld: function (data) {
            var order = this.openOrder;
            if (data.klaar && order) {
                if (window.showToast) {
                    window.showToast('success', gettext('Betaald met cadeaubon. Nog %(bedrag)s op de bon.')
                        .split('%(bedrag)s').join(this.euro(data.bon_saldo)));
                }
                this.doneVia = gettext('Cadeaubon');
                this.step = 'done';
                this._removeSoon(order.id);
                return;
            }
            this.deelBinnen();
        }
    };
};
