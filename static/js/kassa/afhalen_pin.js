/*
 * Kassa "afhalen": de pinbetaling van een afhaal-order.
 *
 * Twee wegen. Staat er een Mollie-pinterminal aan dit toestel gekoppeld, dan
 * loopt de betaling daar echt overheen (asynchroon, door de webhook afgerond).
 * Heeft de bakkerij geen pinautomaat, dan legt de kassier de pin hier handmatig
 * vast. Wat daar tussenin zit (wel terminals, dit toestel nog niet gekoppeld)
 * hoort de kassier te zien, niet stil op het handmatige pad te vallen.
 *
 * Wordt net als de zaal-mixins in window.kassaAfhalen gemerged, dus `this` is
 * hetzelfde object; de kaart-staat (openId, step, busy) woont in afhalen.js.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaAfhalenPinMixin = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var pgettext = window.django && typeof django.pgettext === 'function'
        ? django.pgettext
        : function (c, s) { return s; };

    return {
        // Pinterminal-betaling (richting 2: alleen als dit toestel een terminal heeft).
        pinAmount: '',
        pinOrderId: null,
        pinCancelling: false,
        // De terminals van deze bakkerij + de keuze van dit toestel, uit dezelfde
        // json_scripts die verkoop.js leest (shell.html:165-166). Geen keuze terwijl
        // er wel terminals zijn = een toestel dat nog gekoppeld moet worden, niet
        // een bakkerij zonder pinautomaat; zie payPin().
        pinTerminals: [],
        selectedTerminalId: null,
        // De order die wacht tot de kassier een terminal heeft gekozen.
        pinKiesOrder: null,
        // Zelfde signalen als de verkoopflow (verkoop.js): na twintig seconden stilte
        // een rustige regel, na negentig seconden de achtervang-melding. Hier ontbraken
        // ze allebei, waardoor het scherm bij een stille terminal eeuwig bleef wachten:
        // qr_sale_state geeft voor een afhaalorder altijd 'waiting' terug, want die
        // blijft op ready_pickup staan (kassa/services/checkout.py:221-229).
        pinQuiet: false,
        pinTimedOut: false,
        // Zie verkoop.js: na afbreken kan het bedrag nog op de pinautomaat staan en wij
        // kunnen dat daar niet weghalen. Alleen na een afbreek-actie van de kassier, niet
        // wanneer de betaling zelf mislukte: dan is de terminal al klaar met die opdracht.
        pinRestOpTerminal: false,
        pinUnconfirmedOrder: null, // order-id waarvan de laatste pin niet bevestigd is
        _pinPoll: null,
        _pinPollStartedAt: null,
        _pinQuietMs: 20000,
        _pinTimeoutMs: 90000,

        /** Leest de terminals van de bakkerij + de keuze van dit toestel in.
         *  Wordt vanuit init() in afhalen.js aangeroepen, na het laden van de lijst. */
        _initPinTerminals: function () {
            this.pinTerminals = this._readJsonScript('kassa-terminals', []) || [];
            this.selectedTerminalId = this._readJsonScript('kassa-selected-terminal', null);
        },

        // ── Pin (richting 2) ──────────────────────────────────
        // Heeft dit toestel een gekoppelde Mollie-terminal, dan loopt pin écht
        // over de terminal (asynchroon, webhook-afgerond, net als de verkoop-pin).
        // Heeft de bakkerij geen enkele terminal, dan is het directe toonbankpad
        // juist: de klant pint op een losse automaat en de kassier legt dat hier vast.
        //
        // Daartussen zit het gat waar dit scherm geld wegboekte dat niemand ontving:
        // een bakkerij MET terminal op een toestel dat er (nog) geen gekozen heeft,
        // bijvoorbeeld nadat de vertrouwd-cookie verliep. Dat viel stil terug op
        // settleAndPickup('pin'), rondde de order af en haalde hem van het scherm.
        // Nu dezelfde voordeur als verkoop.js:462: koppelen als er één terminal is,
        // anders kiezen. Nooit stil afboeken.
        payPin: function (order) {
            if (this.selectedTerminalId) {
                this.startPinTerminal(order);
                return;
            }
            if (this.pinTerminals.length === 1) {
                this.kiesTerminal(this.pinTerminals[0], order);
                return;
            }
            if (this.pinTerminals.length > 1) {
                this.pinKiesOrder = order;
                this.actionError = '';
                this.step = 'pin_terminal';
                return;
            }
            this.settleAndPickup(order, 'pin');
        },

        /** Koppel *terminal* aan dit toestel en start daarna meteen de betaling.
         *  Spiegel van choosePinTerminal (verkoop.js); het toestel onthoudt de keuze
         *  server-side (KassaTrustedDevice.selected_terminal), dus dit gebeurt één
         *  keer per toestel. Lukt het koppelen niet, dan volgt een nette melding en
         *  wordt er niets geboekt. */
        kiesTerminal: function (terminal, order) {
            if (this.busy || !terminal) return;
            var doelOrder = order || this.pinKiesOrder;
            if (!doelOrder) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            fetch('/api/pin/terminal/set/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({ terminal: terminal.id })
            })
                .then(function (r) { return r.json().then(function (d) { return { ok: r.ok, data: d }; }); })
                .then(function (res) {
                    if (!res.ok) {
                        self.actionError = self._errText(res.data);
                        self.step = 'idle';
                        return;
                    }
                    self.selectedTerminalId = terminal.id;
                    self.pinKiesOrder = null;
                    self.step = 'idle';
                    self.startPinTerminal(doelOrder);
                })
                .catch(function () {
                    self.actionError = gettext('Netwerkfout. Probeer opnieuw.');
                    self.step = 'idle';
                })
                .finally(function () { self.busy = false; });
        },

        /** Vangnet voor als de terminal hapert: pin handmatig vastleggen, precies
         *  wat dit scherm vroeger stilzwijgend deed. Nu een bewuste keuze van de
         *  kassier, met de bakkerijen zonder pinautomaat ongemoeid (die krijgen dit
         *  pad gewoon onder de knop Pin). */
        pinZonderTerminal: function (order) {
            this.pinKiesOrder = null;
            this.step = 'idle';
            this.settleAndPickup(order, 'pin');
        },

        terminalLabel: function (terminal) {
            if (!terminal) return '';
            var delen = [];
            if (terminal.location) delen.push(terminal.location);
            if (terminal.status_label) delen.push(terminal.status_label);
            return delen.join(' - ');
        },

        startPinTerminal: function (order) {
            if (this.busy) return;
            this.busy = true;
            this.actionError = '';
            var self = this;
            var payload = this.metDeel({
                order_id: order.id,
                idempotency_key: this._uuid(),
                expected_total: order.total
            });
            if (order._receiptEmail) payload.receipt_email = order._receiptEmail;
            fetch('/api/pickup/pin/start/', {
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
                    self.pinAmount = res.data.amount || order.total;
                    self.pinOrderId = res.data.order_id;
                    self.step = 'pin';
                    self._startPinPoll(order.id);
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.busy = false; });
        },

        _startPinPoll: function (orderId) {
            this._stopPinPoll();
            this._pinPollStartedAt = Date.now();
            this.pinQuiet = false;
            this.pinTimedOut = false;
            this.pinUnconfirmedOrder = null; // een nieuwe poging is leidend
            this.resetPinMelding();
            var self = this;
            this._pinPoll = setInterval(function () {
                var wachtMs = Date.now() - self._pinPollStartedAt;
                if (!self.pinQuiet && wachtMs >= self._pinQuietMs) {
                    self.pinQuiet = true; // alleen een regel erbij
                }
                if (!self.pinTimedOut && wachtMs >= self._pinTimeoutMs) {
                    self.pinTimedOut = true; // achtervang; de poll loopt door
                }
                fetch('/api/pin/status/?order_id=' + encodeURIComponent(self.pinOrderId), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (!data) return;
                        self.verwerkPinFeedback(data);
                        if (data.state === 'part_paid') {
                            self._stopPinPoll();
                            self.pinOrderId = null;
                            self.deelBinnen();
                        } else if (data.state === 'paid') {
                            self._stopPinPoll();
                            self.doneVia = pgettext('betaalknop', 'Pin');
                            self.step = 'done';
                            self._removeSoon(orderId);
                        } else if (data.state === 'failed') {
                            self._stopPinPoll();
                            self.actionError = gettext('Betaling mislukt of geannuleerd op de terminal.');
                            // Via cancelPin en niet zelf naar 'idle': dat endpoint wist de
                            // settle-marker. Bleef die staan, dan zou een latere en
                            // ongerelateerde betaling deze bestelling stil op afgehaald zetten.
                            self.cancelPin(false);
                        } else if (data.state === 'unconfirmed') {
                            // De aanbieder weet de uitkomst niet: niet als betaald rekenen.
                            // Via cancelPin, om dezelfde reden als hierboven (settle-marker);
                            // de poging staat al opzij en wordt daar niet ingetrokken.
                            self._stopPinPoll();
                            self.pinUnconfirmedOrder = orderId;
                            self.cancelPin(false);
                        }
                    })
                    .catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
            }, 2000);
        },

        _stopPinPoll: function () {
            if (this._pinPoll) {
                clearInterval(this._pinPoll);
                this._pinPoll = null;
            }
            this._pinPollStartedAt = null;
        },

        /** Cashier breekt de pinbetaling af: de poging gaat opzij, de afhaal-order blijft
         *  staan (ready_pickup). Eigen endpoint, NIET het counter-pin_cancel dat de
         *  hele order zou annuleren.
         *
         *  Het antwoord wordt afgewacht i.p.v. best-effort weggestuurd: weigert de server
         *  (bv. er is net toch geld binnen), dan moet de kassier dat zien in plaats van een
         *  scherm dat doet alsof het gelukt is. De bestelling is daarna gewoon weer af te
         *  rekenen, want een opzijgezette poging blokkeert geen volgende pin. */
        cancelPin: function (toonRestMelding) {
            if (this.pinCancelling) return;
            // Alleen de kassier die zelf afbreekt krijgt de rest-melding; de poll geeft
            // false mee, want een mislukte betaling is op de terminal al afgehandeld.
            var toon = toonRestMelding !== false;
            this._stopPinPoll();
            var orderId = this.pinOrderId;
            if (!orderId) {
                this._resetPinStap();
                return;
            }
            var self = this;
            this.pinCancelling = true;
            fetch('/api/pickup/pin/cancel/', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                    'X-Requested-With': 'XMLHttpRequest'
                },
                credentials: 'same-origin',
                body: JSON.stringify({ order_id: orderId })
            })
                .then(function (r) {
                    return r.json().catch(function () { return {}; }).then(function (d) {
                        return { ok: r.ok, data: d };
                    });
                })
                .then(function (res) {
                    if (!res.ok) {
                        self.actionError = self._errText(res.data);
                        return;
                    }
                    self._resetPinStap();
                    self.pinRestOpTerminal = toon;
                })
                .catch(function () { self.actionError = gettext('Netwerkfout. Probeer opnieuw.'); })
                .finally(function () { self.pinCancelling = false; });
        },

        _resetPinStap: function () {
            this.deelBedrag = '';
            this.pinAmount = '';
            this.pinOrderId = null;
            this.pinKiesOrder = null;
            this.pinQuiet = false;
            this.pinTimedOut = false;
            this.pinRestOpTerminal = false;
            this.step = 'idle';
        },
    };
};
