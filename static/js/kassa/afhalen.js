/**
 * Kassa Afhalen-controller — Alpine factory (standalone, geen mandje).
 *
 * Toont de afhaal-orders van vandaag (order_list_api?filter=vandaag_afhalen).
 * Tik een kaart aan -> actiepaneel: al betaald -> "Markeer afgehaald"; nog te
 * betalen -> Contant/Pin (synchroon, record_counter_payment) of Online (QR) via
 * Mollie + webhook. Optioneel bon-mailadres per order.
 *
 * Browser-baseline: Safari 14 (var, geen optional chaining, geen spread).
 */
window.kassaAfhalen = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var pgettext = window.django && typeof django.pgettext === 'function'
        ? django.pgettext
        : function (c, s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    var ctrl = {
        orders: [],
        loading: false,
        loadError: '',
        openId: null, // welke kaart staat open
        busy: false, // bezig met een settle/QR-call
        actionError: '',

        // Sub-state van de open kaart.
        step: 'idle', // 'idle' | 'qr' | 'pin' | 'done'
        qrDataUri: '',
        _btcPoll: null,
        _btcPollStartedAt: null,
        qrOrderId: null,
        _qrPoll: null,
        doneVia: '', // label op de bevestiging

        // Upsell-sheet (extra artikelen): welke order staat open in de sheet.
        // De sheet zelf (kassaUpsellSheet, upsell.js) bezit de running-list +
        // de POST; deze controller opent/sluit hem en ververst de kaart uit
        // de respons via onUpsellApplied().
        upsellOrder: null,

        // Edit (COMMIT_5): debounce-timer voor de regel-wijziging-POST.
        _editTimer: null,

        init: function () {
            this._initPinTerminals();
            var self = this;
            // De vanilla tab-switch (shell.html) seint dat de Afhalen-tab is geopend; dan laden of
            // verversen. Alleen daar: het paneel start pas bij het eerste openen (handheld C10f), vlak
            // vóór dit signaal, dus ook hier laden gaf elke eerste keer dubbel werk.
            window.addEventListener('kassa:afhalen-show', function () { self.load(); });
        },

        // De order die in de detail-modal openstaat (id === openId), of null.
        // Reactief op openId + orders zodat de modal sluit zodra openId leeggaat
        // (bv. na "Markeer afgehaald" via _removeSoon -> closeCard).
        get openOrder() {
            if (this.openId === null) return null;
            for (var i = 0; i < this.orders.length; i++) {
                if (this.orders[i].id === this.openId) return this.orders[i];
            }
            return null;
        },

        get filteredOrders() {
            // Gedeelde zoek-staat (één zoekbalk in de Orders-balk, shell.html).
            var q = (this.$store.kassaOrders.search || '').trim().toLowerCase();
            if (!q) return this.orders;
            return this.orders.filter(function (o) {
                return (o.order_number || '').toLowerCase().indexOf(q) !== -1 ||
                    (o.customer_name || '').toLowerCase().indexOf(q) !== -1;
            });
        },

        load: function () {
            this.loading = true;
            this.loadError = '';
            var self = this;
            fetch('/orders/api/list/?filter=vandaag_afhalen&limit=200', {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    if (!data) { self.loadError = gettext('Lijst kon niet geladen worden.'); return; }
                    self.orders = (data.items || []).filter(function (o) {
                        return o.status !== 'completed' && o.status !== 'cancelled';
                    });
                })
                .catch(function () { self.loadError = gettext('Netwerkfout bij laden.'); })
                .finally(function () { self.loading = false; });
        },

        openCard: function (id) {
            if (this.openId === id) return;
            this._stopQrPoll();
            this._stopPinPoll();
            this.openId = id;
            this.step = 'idle';
            this.actionError = '';
            this.qrDataUri = '';
            this.qrOrderId = null;
            this.pinAmount = '';
            this.pinOrderId = null;
            this.pinQuiet = false;
            this.pinTimedOut = false;
            this.pinRestOpTerminal = false;
            this.doneVia = '';
            this.deelBedrag = '';
            this.splitsOpen = false;
        },

        closeCard: function () {
            this._stopQrPoll();
            this._stopPinPoll();
            this.openId = null;
            this.step = 'idle';
            this.actionError = '';
        },

        // ── Upsell: extra artikelen toevoegen via de sheet ────
        openUpsell: function (order) {
            this.upsellOrder = order;
        },

        closeUpsell: function () {
            this.upsellOrder = null;
        },

        /**
         * Ververs de kaart uit het upsell-antwoord (UI rekent nooit zelf): zet
         * het nieuwe ordertotaal zodat de badge, de afreken-vraag en het
         * expected_total dat settle/QR meesturen meteen kloppen. Onthoud het
         * opgetelde extra-bedrag voor de client-side subregel "waarvan EUR X
         * extra artikelen" (besluit: mag na een verse load verdwijnen).
         */
        onUpsellApplied: function (detail) {
            if (!detail) return;
            var order = null;
            for (var i = 0; i < this.orders.length; i++) {
                if (this.orders[i].id === detail.order_id) { order = this.orders[i]; break; }
            }
            if (order) {
                var oldTotal = parseFloat(order.total) || 0;
                var newTotal = parseFloat(detail.new_total);
                if (!isNaN(newTotal)) {
                    var delta = newTotal - oldTotal;
                    order.total = detail.new_total;
                    if (delta > 0) {
                        order._extraArtikelen = (parseFloat(order._extraArtikelen) || 0) + delta;
                    }
                }
                // Server-geleverd restbedrag: stuurt het betaalpaneel aan (een
                // vooruitbetaalde order krijgt nu een openstaand saldo > 0).
                order.openstaand_saldo = detail.openstaand_saldo;
                // Ververs de regels zodat het zojuist toegevoegde artikel in het
                // inhoud-lijstje verschijnt en meteen bewerkbaar/verwijderbaar is
                // (server leidend; zonder dit bleef de kaart de oude regels tonen).
                if (detail.lines) order.lines = detail.lines;
            }
            this.closeUpsell();
        },

        // ── Bewerken: stepper + verwijder (COMMIT_5) ──────────
        // Muteren de regel optimistisch en POSTen (gedebounced) naar het
        // edit-endpoint; de respons is leidend (server herberekent prijzen +
        // saldo). _origTotal bewaart het totaal bij het begin van de wijziging
        // voor het doorgestreepte "oude" bedrag.
        incLine: function (order, line) {
            this._beginEdit(order);
            line.quantity = (parseInt(line.quantity, 10) || 0) + 1;
            this._scheduleEdit(order);
        },

        decLine: function (order, line) {
            if ((parseInt(line.quantity, 10) || 0) <= 1) return;
            this._beginEdit(order);
            line.quantity = parseInt(line.quantity, 10) - 1;
            this._scheduleEdit(order);
        },

        removeLine: function (order, line) {
            if (!order.lines || order.lines.length <= 1) {
                this.actionError = gettext('Een order moet minstens 1 regel houden.');
                return;
            }
            this._beginEdit(order);
            order.lines = order.lines.filter(function (l) { return l.id !== line.id; });
            this._scheduleEdit(order);
        },

        _beginEdit: function (order) {
            if (order._origTotal === undefined || order._origTotal === null) {
                order._origTotal = order.total;
            }
            this.actionError = '';
        },

        _scheduleEdit: function (order) {
            var self = this;
            if (this._editTimer) clearTimeout(this._editTimer);
            this._editTimer = setTimeout(function () { self._postEdit(order); }, 350);
        },

        _postEdit: function (order) {
            var self = this;
            var lines = order.lines.map(function (l) {
                return { line_id: l.id, quantity: parseInt(l.quantity, 10) };
            });
            fetch('/api/pickup/edit-lines/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({ order_id: order.id, lines: lines })
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) {
                        // Server weigerde (bv. lege order/niet-bewerkbaar): herlaad
                        // zodat de kaart weer met de echte serverstand klopt.
                        self.actionError = self._errText(res.data);
                        self.load();
                        return;
                    }
                    order.lines = res.data.lines;
                    order.total = res.data.new_total;
                    order.openstaand_saldo = res.data.openstaand_saldo;
                    order.terug_saldo = res.data.terug_saldo;
                })
                .catch(function () { self.actionError = gettext('Netwerkfout bij wijzigen.'); self.load(); });
        },

        // "Contant terug" bevestigen -> legt de terugbetaling vast (COMMIT_4).
        // Server-leidend: het bedrag is order.terug_saldo, niet client-berekend.
        confirmRefund: function (order) {
            if (this.busy) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            fetch('/api/pickup/refund/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({
                    order_id: order.id,
                    expected_refund: order.terug_saldo,
                    idempotency_key: self._uuid()
                })
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) { self.actionError = self._errText(res.data); return; }
                    order.total = res.data.new_total;
                    order.openstaand_saldo = res.data.openstaand_saldo;
                    order.terug_saldo = res.data.terug_saldo;
                    if (res.data.lines) order.lines = res.data.lines;
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        },

        // ── Display-helpers ───────────────────────────────────
        euro: function (v) {
            return new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' }).format(parseFloat(v) || 0);
        },

        // Openstaand saldo van een order (server-geleverd, nooit zelf berekend).
        // Bepaalt of de kaart het betaalpaneel (saldo > 0) of "Markeer afgehaald"
        // (saldo <= 0) toont. Fallback voor orders die (nog) geen openstaand_saldo
        // meekregen: betaald -> 0, anders het volle totaal.
        saldo: function (order) {
            var s = order.openstaand_saldo;
            if (s !== undefined && s !== null && s !== '') {
                return parseFloat(s) || 0;
            }
            return order.payment_paid ? 0 : (parseFloat(order.total) || 0);
        },

        // Aan de balie terug te geven bedrag (server-geleverd, COMMIT_5). > 0 ->
        // de kaart toont het "Contant terug"-paneel; spiegel van saldo (een van
        // beide is altijd 0).
        terugSaldo: function (order) {
            var t = order.terug_saldo;
            if (t !== undefined && t !== null && t !== '') return parseFloat(t) || 0;
            return 0;
        },

        // Of het totaal sinds het begin van de wijziging is veranderd (voor het
        // doorgestreepte oude bedrag bij "Nieuw totaal").
        totalChanged: function (order) {
            if (order._origTotal === undefined || order._origTotal === null) return false;
            return (parseFloat(order._origTotal) || 0) !== (parseFloat(order.total) || 0);
        },

        orderSub: function (order) {
            // Het bedrag staat nu in de status-badge (naam-hero-layout); de
            // sub toont alleen nog afhaaltijd + locatie.
            var parts = [];
            if (order.pickup_time) parts.push(zin(gettext('afhaal %(tijd)s'), { tijd: order.pickup_time }));
            else if (order.pickup_date_display) parts.push(order.pickup_date_display);
            if (order.pickup_location_name) parts.push(order.pickup_location_name);
            return parts.join(' · ');
        },

        // ── Synchroon: markeer afgehaald / contant / pin ──────
        settle: function (order, action, method) {
            if (this.busy) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            var payload = { order_id: order.id, action: action };
            if (method) payload.method = method;
            this.metDeel(payload);
            if (order._receiptEmail) payload.receipt_email = order._receiptEmail;
            // Het bedrag dat de medewerker op het scherm zag; de server weigert
            // af te rekenen als het ordertotaal intussen is gewijzigd.
            payload.expected_total = order.total;
            fetch('/api/pickup/settle/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) { self.actionError = self._errText(res.data); return; }
                    if (res.data.status !== 'completed' && action === 'settle_and_pickup') {
                        self.deelBinnen();
                        return;
                    }
                    self.doneVia = self._methodLabel(method);
                    self.step = 'done';
                    self._removeSoon(order.id);
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        },

        markPickedUp: function (order) { this.settle(order, 'mark_picked_up', ''); },
        settleAndPickup: function (order, method) { this.settle(order, 'settle_and_pickup', method); },

        // ── Online (QR) betaling ──────────────────────────────
        startQr: function (order) {
            if (this.busy) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            var payload = this.metDeel({ order_id: order.id });
            if (order._receiptEmail) payload.receipt_email = order._receiptEmail;
            payload.expected_total = order.total;
            fetch('/api/pickup/qr/start/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) { self.actionError = self._errText(res.data); return; }
                    self.qrDataUri = res.data.qr_data_uri || '';
                    self.qrOrderId = res.data.order_id;
                    self.step = 'qr';
                    self._startQrPoll(order.id);
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        },

        _startQrPoll: function (orderId) {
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
                        if (data.state === 'part_paid') {
                            self._stopQrPoll();
                            self.deelBinnen();
                        } else if (data.state === 'paid') {
                            self._stopQrPoll();
                            self.doneVia = data.method_label || gettext('Online betaling');
                            self.step = 'done';
                            self._removeSoon(orderId);
                        } else if (data.state === 'failed') {
                            self._stopQrPoll();
                            self.actionError = gettext('Betaling mislukt of geannuleerd.');
                            self.step = 'idle';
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

        /** Cashier breekt de QR af: alleen de QR-poging stopt, de order blijft staan. */
        cancelQr: function () {
            this._stopQrPoll();
            var orderId = this.qrOrderId;
            if (orderId) {
                fetch('/api/pickup/qr/cancel/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this._csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({ order_id: orderId })
                }).catch(function () { /* best-effort: marker wordt anders bij volgende load genegeerd */ });
            }
            this.qrDataUri = '';
            this.qrOrderId = null;
            this.deelBedrag = '';
            this.step = 'idle';
        },

        // ── Bitcoin-betaling (Lightning) ─────────────────────
        /** Start bitcoin tegen deze afhaal-order; rekent het openstaande saldo af. */
        startBitcoin: function (order) {
            if (this.busy) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            var payload = this.metDeel({ order_id: order.id, expected_total: order.total });
            if (order._receiptEmail) payload.receipt_email = order._receiptEmail;
            fetch('/api/pickup/bitcoin/start/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify(payload)
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) { self.actionError = self._errText(res.data); return; }
                    self.qrDataUri = res.data.qr_data_uri || '';
                    self.qrOrderId = res.data.order_id;
                    self.step = 'bitcoin';
                    self._startBtcPoll(order.id);
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        },

        _startBtcPoll: function (orderId) {
            this._stopBtcPoll();
            var self = this;
            this._btcPollStartedAt = Date.now();
            this._btcPoll = setInterval(function () {
                if (Date.now() - self._btcPollStartedAt > 300000) {
                    // Vangnet naast de serverkant: bij een dood netwerk hoort de
                    // poll nooit dat de invoice verliep.
                    self._stopBtcPoll();
                    self.actionError = gettext('Geen betaling ontvangen. Probeer pin of contant.');
                    self.step = 'idle';
                    return;
                }
                fetch('/api/qr/status/?order_id=' + encodeURIComponent(self.qrOrderId), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (!data) return;
                        if (data.state === 'part_paid') {
                            self._stopBtcPoll();
                            self.deelBinnen();
                        } else if (data.state === 'paid') {
                            self._stopBtcPoll();
                            self.doneVia = 'Bitcoin';
                            self.step = 'done';
                            self._removeSoon(orderId);
                        } else if (data.state === 'failed') {
                            self._stopBtcPoll();
                            self.actionError = gettext('Betaling verlopen of mislukt. Probeer pin of contant.');
                            self.step = 'idle';
                        }
                    })
                    .catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
            }, 2500);
        },

        _stopBtcPoll: function () {
            if (this._btcPoll) {
                clearInterval(this._btcPoll);
                this._btcPoll = null;
            }
        },

        /** Cashier breekt bitcoin af: de poging stopt, de order blijft staan. */
        cancelBitcoin: function () {
            this._stopBtcPoll();
            var orderId = this.qrOrderId;
            if (orderId) {
                // Hergebruikt het QR-annuleer-endpoint: dat is methode-neutraal en
                // wist de marker, zodat een late webhook de order niet alsnog afhaalt.
                fetch('/api/pickup/qr/cancel/', {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': this._csrf(),
                        'X-Requested-With': 'XMLHttpRequest'
                    },
                    credentials: 'same-origin',
                    body: JSON.stringify({ order_id: orderId })
                }).catch(function () { /* best-effort: marker wordt anders bij volgende load genegeerd */ });
            }
            this.qrDataUri = '';
            this.qrOrderId = null;
            this.deelBedrag = '';
            this.step = 'idle';
        },

        /** Toon de bevestiging kort, haal de order daarna uit de lijst. */
        _removeSoon: function (id) {
            var self = this;
            setTimeout(function () {
                self.orders = self.orders.filter(function (o) { return o.id !== id; });
                if (self.openId === id) self.closeCard();
            }, 1800);
        },

        _methodLabel: function (method) {
            if (method === 'contant') return gettext('Contant');
            if (method === 'pin') return pgettext('betaalknop', 'Pin');
            if (method === 'mollie') return gettext('Online betaling');
            if (method === 'cadeaubon') return gettext('Cadeaubon');
            return method || '';
        },

        _csrf: function () {
            var m = document.cookie.match(/csrftoken=([^;]+)/);
            return m ? m[1] : '';
        },

        _readJsonScript: function (id, fallback) {
            var el = document.getElementById(id);
            if (!el) return fallback;
            try {
                return JSON.parse(el.textContent);
            } catch (e) {
                return fallback;
            }
        },

        // UUID v4 voor de refund-idempotency-key. Safari 14 heeft geen
        // crypto.randomUUID; Math.random volstaat (server-uniek per poging).
        _uuid: function () {
            return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
                var r = (Math.random() * 16) | 0;
                var v = c === 'x' ? r : ((r & 0x3) | 0x8);
                return v.toString(16);
            });
        },

        _errText: function (data) {
            if (data && typeof data.detail === 'string') return data.detail;
            return gettext('Er ging iets mis. Controleer en probeer opnieuw.');
        }
    };

    // De pinbetaling staat apart (afhalen_pin.js), zelfde object: de kaart-staat
    // hierboven en de pin-staat daar leven samen op deze controller.
    if (window.kassaAfhalenPinMixin) {
        var pin = window.kassaAfhalenPinMixin();
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(pin));
        // Melding van de pinautomaat en de popup voor de kassier (pin_feedback.js).
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaPinFeedbackMixin()));
    }
    if (window.kassaAfhaalSplitsenMixin) {
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaAfhaalSplitsenMixin()));
    }
    // Cadeaubon op de open order: venster en regels uit cadeaubon.js, haken uit afhaal_cadeaubon.js.
    if (window.kassaCadeaubonMixin && window.kassaAfhaalCadeaubonMixin) {
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaCadeaubonMixin()));
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaAfhaalCadeaubonMixin()));
    }
    // Korting of actiecode op de open order: modal uit korting.js, toepassen via afhaal_korting.js.
    if (window.kassaKortingMixin && window.kassaAfhaalKortingMixin) {
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaKortingMixin()));
        Object.defineProperties(ctrl, Object.getOwnPropertyDescriptors(window.kassaAfhaalKortingMixin()));
    }
    return ctrl;
};
