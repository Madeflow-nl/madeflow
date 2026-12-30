/**
 * Kassa Verkoop: online (QR) en bitcoin afrekenen.
 *
 * Mixin voor verkoop.js (window.kassaVerkoop legt hem op hetzelfde object als de
 * mandje-kern), dus `this` is het verkoopscherm: checkoutStep, paying, errorMsg,
 * _completeSale, _csrf en _errText wonen in verkoop.js en cart.js.
 *
 * Verplaatst uit verkoop.js zonder gedragswijziging (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_00).
 */
(function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    window.kassaVerkoopBetalenMixin = function () {
        return {
            // QR-betaling (Online): qr -> poll -> paid.
            qrDataUri: '',
            qrOrderId: null,
            _qrPoll: null,
            // Bitcoin (Lightning): bitcoin -> poll -> paid. Eigen timeout, want een
            // BTCPay-invoice verloopt; zonder cutoff blijft het scherm hangen.
            _btcPoll: null,
            _btcPollStartedAt: null,
            _btcPollMs: 2500,
            _btcTimeoutMs: 300000,

            // ── Online (QR) betaling ──────────────────────────────
            startQrSale: function () {
                if (this.paying) return;
                this.paying = true;
                this.errorMsg = '';
                var self = this;
                var payload = this.metKorting(this.metLosseBon({
                    lines: this.cartLinesPayload(),
                    receipt_email: this.receiptEmail || '',
                    idempotency_key: this._idempotencyKey
                }));
                fetch('/api/qr/start/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this._csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify(payload)
                })
                    .then(function (r) {
                        return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                    })
                    .then(function (res) {
                        if (!res.ok) {
                            self.errorMsg = self._errText(res.data);
                            self.checkoutStep = 'error';
                            return;
                        }
                        self.qrDataUri = res.data.qr_data_uri || '';
                        self.qrOrderId = res.data.order_id;
                        self.checkoutStep = 'qr';
                        self._startQrPoll();
                    })
                    .catch(function () {
                        self.errorMsg = gettext('Netwerkfout. Probeer opnieuw.');
                        self.checkoutStep = 'error';
                    })
                    .finally(function () { self.paying = false; });
            },

            _startQrPoll: function () {
                this._stopQrPoll();
                var self = this;
                this._qrPoll = setInterval(function () {
                    fetch('/api/qr/status/?order_id=' + encodeURIComponent(self.qrOrderId), {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin'
                    })
                        .then(function (r) { return r.ok ? r.json() : null; })
                        .then(function (data) {
                            if (!data) return;
                            if (data.state === 'paid') {
                                self._stopQrPoll();
                                self._completeSale({ total: String(self.orderTotal), method: 'mollie', method_naam: data.method_label || '', order_id: self.qrOrderId });
                            } else if (data.state === 'failed') {
                                self._stopQrPoll();
                                self.errorMsg = gettext('Betaling mislukt of geannuleerd.');
                                self.checkoutStep = 'error';
                            }
                        })
                        .catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
                }, 2500);
            },

            _stopQrPoll: function () {
                if (this._qrPoll) {
                    clearInterval(this._qrPoll);
                    this._qrPoll = null;
                }
            },

            /** Cashier klikt de QR weg vóór betaling: order annuleren, terug naar mandje. */
            cancelQrSale: function () {
                this._stopQrPoll();
                var orderId = this.qrOrderId;
                var self = this;
                if (orderId) {
                    fetch('/api/qr/cancel/', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': this._csrf(),
                            'X-Requested-With': 'XMLHttpRequest'
                        },
                        credentials: 'same-origin',
                        body: JSON.stringify({ order_id: orderId })
                    }).catch(function () { /* best-effort; order blijft anders onbetaald hangen */ });
                }
                this.qrDataUri = '';
                this.qrOrderId = null;
                this._idempotencyKey = self._genUuid();
                this.checkoutStep = 'pay';
            },

            // ── Bitcoin-betaling (Lightning) ─────────────────────
            /** Start een bitcoin-betaling: haal de betaalcode op en toon 'm als QR. */
            startBitcoinSale: function () {
                if (this.paying) return;
                this.paying = true;
                this.errorMsg = '';
                var self = this;
                var payload = this.metKorting(this.metLosseBon({
                    lines: this.cartLinesPayload(),
                    receipt_email: this.receiptEmail || '',
                    idempotency_key: this._idempotencyKey
                }));
                fetch('/api/bitcoin/start/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this._csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify(payload)
                })
                    .then(function (r) {
                        return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                    })
                    .then(function (res) {
                        if (!res.ok) {
                            self.errorMsg = self._errText(res.data);
                            self.checkoutStep = 'error';
                            return;
                        }
                        self.qrDataUri = res.data.qr_data_uri || '';
                        self.qrOrderId = res.data.order_id;
                        self.checkoutStep = 'bitcoin';
                        self._startBtcPoll();
                    })
                    .catch(function () {
                        self.errorMsg = gettext('Netwerkfout. Probeer opnieuw.');
                        self.checkoutStep = 'error';
                    })
                    .finally(function () { self.paying = false; });
            },

            _startBtcPoll: function () {
                this._stopBtcPoll();
                var self = this;
                this._btcPollStartedAt = Date.now();
                this._btcPoll = setInterval(function () {
                    if (Date.now() - self._btcPollStartedAt > self._btcTimeoutMs) {
                        // Vangnet naast de server-kant: een verlopen invoice komt daar
                        // als 'failed' terug, maar bij een dood netwerk nooit.
                        self._stopBtcPoll();
                        self.errorMsg = gettext('Geen betaling ontvangen. Probeer pin of contant.');
                        self.checkoutStep = 'error';
                        return;
                    }
                    fetch('/api/qr/status/?order_id=' + encodeURIComponent(self.qrOrderId), {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin'
                    })
                        .then(function (r) { return r.ok ? r.json() : null; })
                        .then(function (data) {
                            if (!data) return;
                            if (data.state === 'paid') {
                                self._stopBtcPoll();
                                self._completeSale({ total: String(self.orderTotal), method: 'bitcoin', order_id: self.qrOrderId });
                            } else if (data.state === 'failed') {
                                self._stopBtcPoll();
                                self.errorMsg = gettext('Betaling verlopen of mislukt. Probeer pin of contant.');
                                self.checkoutStep = 'error';
                            }
                        })
                        .catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
                }, this._btcPollMs);
            },

            _stopBtcPoll: function () {
                if (this._btcPoll) {
                    clearInterval(this._btcPoll);
                    this._btcPoll = null;
                }
            },

            /** Cashier klikt de bitcoin-QR weg vóór betaling: order annuleren, terug naar mandje. */
            cancelBitcoinSale: function () {
                this._stopBtcPoll();
                var orderId = this.qrOrderId;
                var self = this;
                if (orderId) {
                    fetch('/api/qr/cancel/', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': this._csrf(),
                            'X-Requested-With': 'XMLHttpRequest'
                        },
                        credentials: 'same-origin',
                        body: JSON.stringify({ order_id: orderId })
                    }).catch(function () { /* best-effort; order blijft anders onbetaald hangen */ });
                }
                this.qrDataUri = '';
                this.qrOrderId = null;
                // Verse sleutel: anders levert een tweede poging de zojuist
                // geannuleerde order met de oude QR terug.
                this._idempotencyKey = self._genUuid();
                this.checkoutStep = 'pay';
            },
        };
    };
})();
