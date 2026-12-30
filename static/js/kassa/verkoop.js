/**
 * Kassa Verkoop-controller — Alpine factory.
 *
 * Bouwt op de gedeelde mandje-kern (`window.kassaCartMixin`, static/js/kassa/cart.js)
 * en voegt de afreken-flow toe: cart -> pay -> (paid | qr | error). Betaling
 * contant (synchroon), Pin (fysieke terminal) of Online (QR) via Mollie + webhook.
 *
 * De flow-specifieke state/methodes worden met
 * `Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl))` op de
 * mandje-kern gelegd zodat de getters (activePriceCategory, canCheckout) als
 * getters behouden blijven.
 *
 * Browser-baseline: kassa/backoffice-JS mag modern.
 */

window.kassaVerkoop = function () {
    var cart = window.kassaCartMixin();
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var pgettext = window.django && typeof django.pgettext === 'function'
        ? django.pgettext
        : function (c, s) { return s; };

    var ctrl = {
        cartStorageKey: 'kassa_verkoop_cart',

        /** Mandje herstellen uit localStorage bij page-load (overleeft refresh/swipe). */
        init: function () {
            this.loadCart();
            this.initLosseBon(); // na loadCart: markering hoort bij een gevuld mandje
            if (this.initKorting) this.initKorting(); // korting.js: herstellen, mandje volgen
            this.pinTerminals = this._readJsonScript('kassa-terminals', []);
            this.selectedTerminalId = this._readJsonScript('kassa-selected-terminal', null);
            var self = this;
            // De Zaal-tab is een stand binnen dit paneel: de plattegrond leeft in
            // deze Alpine-root, want die levert ook het mandje.
            window.addEventListener('kassa:zaal-open', function () {
                if (self.zaalOpen) return;
                self.zaalOpen = true;
                self.openZaal();
            });
            window.addEventListener('kassa:zaal-close', function () {
                self.zaalOpen = false;
            });
            // De kolom "Open tafels" staat altijd in beeld en ververst zichzelf,
            // ook als de zaal-overlay dicht is.
            if (this.startTafelKolom) { this.startTafelKolom(); }
        },

        // Afreken-flow: cart -> pay -> paid (of qr / error).
        checkoutStep: 'cart',
        selectedMethod: null,
        receiptEmail: '',
        paying: false,
        errorMsg: '',
        result: null, // { total, method, order_number, receipt_sent }
        _idempotencyKey: null,

        // Pin-terminal: terminalkeuze -> start -> poll -> paid/failed/timeout.
        pinTerminals: [],
        selectedTerminalId: null,
        softposUrl: '',
        pinOrderId: null,
        pinCancelling: false,
        pinCancelError: '',
        pinTimedOut: false,
        // Blijft het twintig seconden stil, dan wijst een rustige regel de weg naar de
        // Annuleren-knop die er toch al staat. Een luisterende terminal laat binnen
        // dertien tot achttien seconden van zich horen (gemeten 21 augustus 2026), dus
        // daarna is stilte een signaal. Geen automatische beslissing: een klant die zijn
        // pas zoekt levert exact hetzelfde beeld op, dus de betaling loopt gewoon door.
        pinQuiet: false,
        // Na afbreken kan het bedrag nog op de pinautomaat staan: Mollie laat ons geen
        // enkel commando naar het apparaat sturen (de Terminals-API kent alleen opsommen
        // en opvragen). Bij een werkende terminal staat het er altijd, dus deze regel
        // staat bijna nooit voor niets; bij een dood apparaat is hij onschadelijk.
        pinRestOpTerminal: false,
        _pinPoll: null,
        _pinPollStartedAt: null,
        _pinPollMs: 2000,
        _pinQuietMs: 20000,
        _pinTimeoutMs: 90000,
        // Auto-reset van het 'betaald'-scherm: anders blijft de vorige verkoop met
        // bedrag in beeld en ziet de volgende klant een verkeerd totaal.
        _paidResetTimer: null,
        _paidAutoResetMs: 30000,
        _lastErrorFlow: '',

        // Verkoop is toonbank-prijs (retail). Uitzondering: een losse bon bij een
        // gefactureerde afhaalorder rekent tegen de prijs van die klant
        // (verkoop_losse_bon.js); de server bepaalt die prijs, dit is de weergave.
        get activePriceCategory() {
            return this.losseBon ? this.losseBon.priceSlug : 'retail';
        },

        get canCheckout() {
            return this.orderLines.length > 0;
        },

        startCheckout: function () {
            if (this.orderLines.length === 0) return;
            // Eén idempotency-key per afreken-poging; blijft stabiel bij retry.
            this._idempotencyKey = this._genUuid();
            this.selectedMethod = null;
            this.errorMsg = '';
            this.checkoutStep = 'pay';
            this.cartOpen = true; // telefoon: sheet open
        },

        cancelCheckout: function () {
            this._stopQrPoll();
            this._stopPinPoll();
            this.pinCancelling = false;
            this.pinCancelError = '';
            this.pinTimedOut = false;
            this.pinQuiet = false;
            // pinRestOpTerminal blijft bewust staan: terug naar het mandje is juist de
            // handeling waarvoor de melding bedoeld is (stoppen, aanpassen, opnieuw
            // pinnen). Hij verdwijnt bij een nieuwe pin of bij een nieuwe verkoop.
            this.checkoutStep = 'cart';
            this.selectedMethod = null;
            this.errorMsg = '';
            this._lastErrorFlow = '';
        },

        retryAfterError: function () {
            if (this.pinCancelling || this.pinCancelError) return;
            if (/^pin/.test(this._lastErrorFlow)) {
                this._idempotencyKey = this.pinSleutelVoorOpnieuw();
                this.pinOrderId = null;
                this.errorMsg = '';
                this.pinTimedOut = false;
                this._lastErrorFlow = '';
                this.startPinSale();
                return;
            }
            // Zelfde idempotency-key hergebruiken: als de eerste poging
            // server-side toch slaagde, levert de retry dezelfde order op.
            this.errorMsg = '';
            this._lastErrorFlow = '';
            this.checkoutStep = 'pay';
        },

        /** Reken af met contant of pin. */
        finalizeSale: function (method) {
            if (this.paying) return;
            this.selectedMethod = method;
            this.paying = true;
            this.errorMsg = '';
            var self = this;
            var payload = this.metKorting(this.metLosseBon({
                lines: this.cartLinesPayload(),
                method: method,
                receipt_email: this.receiptEmail || '',
                idempotency_key: this._idempotencyKey
            }));
            fetch('/api/checkout/', {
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
                    // Wel verbinding, maar uitgelogd (Korenschoof, 21 nov 2026): niet als offline
                    // verkoop bewaren, want dan staat er "wacht op verbinding" terwijl
                    // internet gewoon werkt. sessie.js stuurt naar het pin-scherm.
                    if (r.redirected || r.status === 401 || r.status === 403) {
                        throw { uitgelogd: true };
                    }
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!res.ok) {
                        self.errorMsg = self._errText(res.data);
                        self.checkoutStep = 'error';
                        return;
                    }
                    self._completeSale(res.data);
                })
                .catch(function (fout) {
                    if (fout && fout.uitgelogd) {
                        self.errorMsg = gettext('De kassa is uitgelogd. Voer je PIN opnieuw in; het mandje blijft bewaard.');
                        self.checkoutStep = 'error';
                        return;
                    }
                    if (self._bewaarOffline(payload, method)) return;
                    self.errorMsg = (self.bonInMandje && self.bonInMandje())
                        ? gettext('Geen verbinding: een cadeaubon verkopen kan alleen online.')
                        : gettext('Netwerkfout. Probeer opnieuw.');
                    self.checkoutStep = 'error';
                })
                .finally(function () { self.paying = false; });
        },

        /** Offline afrekenen: bij een netwerkfout de verkoop in de wachtrij van dit
         * apparaat zetten (wachtrij.js). Alleen contant en pin zonder terminal; de
         * idempotency-key gaat mee, dus een verkoop die toch binnen was telt 1x.
         * Geeft false als offline afrekenen uit staat of opslaan niet lukt. */
        _bewaarOffline: function (payload, method) {
            var rij = window.kassaWachtrij;
            if (!rij || (method !== 'contant' && method !== 'pin')) return false;
            if (!this.kortingMagOffline()) return false; // een code toetst alleen de server
            // Een cadeaubon krijgt zijn code van de server: zonder verbinding is er geen bon.
            if (this.bonInMandje && this.bonInMandje()) return false;
            var offlinePayload = Object.assign({}, payload, {
                offline_afgerekend_op: new Date().toISOString()
            });
            if (!rij.voegToe(offlinePayload)) return false;
            rij.meldVerbindingWeg();
            this._completeSale({
                total: String(this.orderTotal),
                method: method,
                receipt_sent: false,
                offline: true
            });
            return true;
        },

        /** Markeer de verkoop als betaald: succes-scherm + mandje leeg + auto-reset.
         * Na _paidAutoResetMs valt het scherm terug naar een schone verkoop, zodat
         * de vorige (betaalde) order met bedrag/QR niet voor de volgende klant
         * blijft staan. De kassier kan altijd zelf op "Nieuwe verkoop" tikken. */
        _completeSale: function (result) {
            this.result = result;
            this.checkoutStep = 'paid';
            if (this.bonToonVerkocht) this.bonToonVerkocht(result && result.order_id);
            this.clearCart(); // mandje + localStorage leeg na afgeronde verkoop
            this._armPaidReset();
        },

        _armPaidReset: function () {
            this._clearPaidReset();
            var self = this;
            this._paidResetTimer = setTimeout(function () {
                if (self.checkoutStep !== 'paid') return;
                // Vangnet: alleen een leeg scherm terugzetten. Staat er inmiddels
                // werk in het mandje, dan blijft dat staan; de reset mag nooit werk
                // weggooien dat na de betaling begon.
                if (self.orderLines.length) return;
                self.newSale();
            }, this._paidAutoResetMs);
        },

        _clearPaidReset: function () {
            if (this._paidResetTimer) {
                clearTimeout(this._paidResetTimer);
                this._paidResetTimer = null;
            }
        },

        /** Start een schone nieuwe verkoop na een afgeronde betaling. */
        newSale: function () {
            this._clearPaidReset();
            this._stopQrPoll();
            this._stopPinPoll();
            this.clearCart();
            this.receiptEmail = '';
            this.selectedMethod = null;
            this.result = null;
            this.errorMsg = '';
            this._idempotencyKey = null;
            this.qrDataUri = '';
            this.qrOrderId = null;
            this.pinOrderId = null;
            this.pinCancelling = false;
            this.pinCancelError = '';
            this.pinTimedOut = false;
            this.pinQuiet = false;
            this.pinRestOpTerminal = false;
            this._lastErrorFlow = '';
            this.checkoutStep = 'cart';
            this.cartOpen = false;
        },

        /** Begin een schone verkoop als de vorige is afgerond (succes-vinkje weg). */
        _resetIfDone: function () {
            if (this.checkoutStep === 'paid') this.newSale();
        },

        // ── Pinterminal-betaling ─────────────────────────────
        /** Is de terminal van dit toestel Tap to Pay (CCV SoftPOS, C17)? */
        pinIsSoftpos: function () {
            var id = this.selectedTerminalId;
            return (this.pinTerminals || []).some(function (t) { return t.id === id && t.softpos; });
        },

        startPinSale: function () {
            if (this.paying || this.pinCancelling) return;
            this.selectedMethod = 'pin';
            this.errorMsg = '';
            this.pinCancelError = '';
            this.pinTimedOut = false;
            this.pinQuiet = false;
            this.pinRestOpTerminal = false;
            this._lastErrorFlow = '';
            if (!this._idempotencyKey) this._idempotencyKey = this._genUuid();

            if (!this.selectedTerminalId) {
                if (this.pinTerminals.length === 1) {
                    this.choosePinTerminal(this.pinTerminals[0]);
                    return;
                }
                if (this.pinTerminals.length === 0) {
                    this.errorMsg = gettext('Er is nog geen pinautomaat gekoppeld.');
                    this.checkoutStep = 'error';
                    return;
                }
                this.checkoutStep = 'pin_terminal';
                return;
            }
            this._startPinPayment();
        },

        choosePinTerminal: function (terminal) {
            if (this.paying || !terminal) return;
            var self = this;
            this.paying = true;
            this.errorMsg = '';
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
                .then(function (r) {
                    return r.json().then(function (d) { return { ok: r.ok, data: d }; });
                })
                .then(function (res) {
                    if (!res.ok) {
                        self.errorMsg = self._errText(res.data);
                        self.checkoutStep = 'error';
                        self.paying = false;
                        return;
                    }
                    self.selectedTerminalId = terminal.id;
                    self.paying = false;
                    self._startPinPayment();
                })
                .catch(function () {
                    self.errorMsg = gettext('Netwerkfout. Probeer opnieuw.');
                    self.checkoutStep = 'error';
                    self.paying = false;
                });
        },

        _startPinPayment: function () {
            if (this.paying) return;
            this._stopQrPoll();
            this._stopPinPoll();
            this.paying = true;
            this.errorMsg = '';
            this.softposUrl = '';
            var self = this;
            var payload = this.metKorting(this.metLosseBon({
                lines: this.cartLinesPayload(),
                receipt_email: this.receiptEmail || '',
                idempotency_key: this._idempotencyKey
            }));
            fetch('/api/pin/start/', {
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
                        self.merkPinStartFout(res.data);
                        self.checkoutStep = 'error';
                        return;
                    }
                    self.pinOrderId = res.data.order_id;
                    self.checkoutStep = 'pin_wait';
                    self._startPinPoll();
                    // Tap to Pay (C17): open de CCV SoftPOS-app. De poll leest de uitkomst bij de
                    // server; wat de app bij terugkeer zegt, telt niet.
                    self.softposUrl = res.data.softpos_url || '';
                    if (self.softposUrl) window.location.href = self.softposUrl;
                })
                .catch(function () {
                    self.errorMsg = gettext('Netwerkfout. Probeer opnieuw.');
                    self.merkPinStartFout(null);
                    self.checkoutStep = 'error';
                })
                .finally(function () { self.paying = false; });
        },

        _startPinPoll: function () {
            this._stopPinPoll();
            this._pinPollStartedAt = Date.now();
            this.pinTimedOut = false;
            this.pinQuiet = false;
            this.resetPinMelding();
            var self = this;
            this._pinPoll = setInterval(function () {
                var wachtMs = Date.now() - self._pinPollStartedAt;
                if (!self.pinQuiet && wachtMs >= self._pinQuietMs) {
                    self.pinQuiet = true; // alleen een regel erbij; de poll loopt door
                }
                if (!self.pinTimedOut && wachtMs >= self._pinTimeoutMs) {
                    self._timeoutPinSale();
                }
                fetch('/api/pin/status/?order_id=' + encodeURIComponent(self.pinOrderId), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) {
                        if (!data) return;
                        self.verwerkPinFeedback(data);
                        if (data.state === 'paid') {
                            self._stopPinPoll();
                            self._completeSale({ total: String(self.orderTotal), method: 'pin', order_id: self.pinOrderId });
                            // Alleen na een pin op de terminal; "Pin zonder terminal" heeft geen bon.
                            if (self.toonPinbonNaBetaling) self.toonPinbonNaBetaling();
                        } else if (data.state === 'failed') {
                            self._stopPinPoll();
                            self.errorMsg = gettext('Betaling mislukt. Geannuleerd op de terminal? Probeer opnieuw of kies een andere methode.');
                            self._lastErrorFlow = 'pin_mislukt'; // alleen hier de kop "Niet betaald"
                            self._idempotencyKey = self._genUuid();
                            self.checkoutStep = 'error';
                        } else if (data.state === 'unconfirmed') {
                            // Uitkomst onbekend: de poging staat aan de serverkant al opzij en
                            // de kassa annuleert niets, want het geld kan binnen zijn.
                            self._stopPinPoll();
                            self.pinOrderId = null;
                            self._idempotencyKey = self._genUuid();
                            self._lastErrorFlow = 'pin';
                            self.checkoutStep = 'pin_unconfirmed';
                        }
                    })
                    .catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
            }, this._pinPollMs);
        },

        _stopPinPoll: function () {
            if (this._pinPoll) {
                clearInterval(this._pinPoll);
                this._pinPoll = null;
            }
            this._pinPollStartedAt = null;
        },

        _timeoutPinSale: function () {
            this.checkoutStep = 'pin_timeout';
            this.pinCancelError = '';
            this.pinTimedOut = true;
            this._lastErrorFlow = 'pin';
        },

        cancelPinSale: function () {
            if (this.pinCancelling) return;
            var orderId = this.pinOrderId;
            var self = this;
            this._stopPinPoll();
            this.pinCancelling = true;
            this.pinCancelError = '';
            this._cancelPinOrder(orderId)
                .then(function () {
                    self.pinOrderId = null;
                    self.pinQuiet = false;
                    self.pinRestOpTerminal = true;
                    self._idempotencyKey = self._genUuid();
                    self.checkoutStep = 'pay';
                })
                .catch(function (message) {
                    self.errorMsg = message || gettext('Annuleren is niet gelukt. Wacht even en probeer opnieuw.');
                    self._lastErrorFlow = 'pin';
                    self.checkoutStep = 'error';
                })
                .finally(function () {
                    self.pinCancelling = false;
                });
        },

        _cancelPinOrder: function (orderId) {
            if (!orderId) return Promise.resolve();
            var self = this;
            return fetch('/api/pin/cancel/', {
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
                    if (!res.ok) throw self._errText(res.data);
                    return res.data;
                });
        },

        terminalGroups: function () {
            var groups = [];
            var byLocation = {};
            (this.pinTerminals || []).forEach(function (terminal) {
                var location = terminal.location || gettext('Pinautomaten');
                if (!byLocation[location]) {
                    byLocation[location] = { location: location, terminals: [] };
                    groups.push(byLocation[location]);
                }
                byLocation[location].terminals.push(terminal);
            });
            return groups;
        },

        terminalIsOnline: function (terminal) {
            var status = String((terminal && terminal.status) || '').toLowerCase();
            return status !== 'offline' && status !== 'inactive';
        },

        terminalMeta: function (terminal) {
            var parts = [];
            if (terminal.model) parts.push(terminal.model);
            parts.push(terminal.status_label || terminal.status || gettext('status onbekend'));
            return parts.join(' · ');
        },

        methodLabel: function (method) {
            if (method === 'contant') return gettext('Contant');
            if (method === 'pin') return pgettext('betaalknop', 'Pin');
            if (method === 'mollie') return gettext('Online betaling');
            if (method === 'cadeaubon') return gettext('Cadeaubon');
            return method || '';
        },

        // Zonder korting.js: geen korting (korting.js overschrijft deze twee).
        metKorting: function (payload) { return payload; },
        kortingMagOffline: function () { return true; },

        _readJsonScript: function (id, fallback) {
            var el = document.getElementById(id);
            if (!el) return fallback;
            try {
                return JSON.parse(el.textContent);
            } catch (e) {
                return fallback;
            }
        }
    };

    Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl));
    // Online (QR) en bitcoin afrekenen (verkoop_betalen.js), zelfde object.
    if (window.kassaVerkoopBetalenMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaVerkoopBetalenMixin()));
    }
    // Zaal (tafelplan): idem; echte bestellingen per tafel (logica in zaal.js).
    if (window.kassaZaalMixin) {
        var zaal = window.kassaZaalMixin();
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(zaal));
    }
    // De bewerk-kant van de zaal staat apart (zaal_bewerken.js), zelfde object.
    if (window.kassaZaalBewerkMixin) {
        var zaalBewerk = window.kassaZaalBewerkMixin();
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(zaalBewerk));
    }
    // De rekening van een tafel (corrigeren, splitsen, fooi, bon, verhuizen).
    if (window.kassaZaalRekeningMixin) {
        var zaalRek = window.kassaZaalRekeningMixin();
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(zaalRek));
    }
    // Het mandje als bonstrook: gekozen regel en tik-gedrag (bon.js).
    if (window.kassaBonMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaBonMixin()));
    }
    // Losse bon bij een gefactureerde afhaalorder (verkoop_losse_bon.js).
    Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaLosseBonMixin()));
    // Korting en actiecode (korting.js); overschrijft orderTotal/subtotalExcl en de
    // standaard metKorting/kortingMagOffline hieronder.
    if (window.kassaKortingMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaKortingMixin()));
    }
    // Melding van de pinautomaat en popup voor de kassier (pin_feedback.js); ook de tafelpin.
    Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaPinFeedbackMixin()));
    // Pinbon op het scherm en de link "Laatste pinbon" (pinbon.js).
    if (window.kassaPinbonMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaPinbonMixin()));
    }
    // De kolom "Open tafels" en het tafelpaneel (tafel_paneel.js). Na de
    // zaal-mixin, want hij leunt op laadZaal en zaalTafels.
    if (window.kassaSplitsenMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaSplitsenMixin()));
    }
    // Cadeaubon inwisselen (cadeaubon.js); leunt op _openBalie van splitsen.js.
    if (window.kassaCadeaubonMixin) {
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(window.kassaCadeaubonMixin()));
    }
    if (window.kassaTafelPaneelMixin) {
        var tafelPaneel = window.kassaTafelPaneelMixin();
        Object.defineProperties(cart, Object.getOwnPropertyDescriptors(tafelPaneel));
    }
    return cart;
};
