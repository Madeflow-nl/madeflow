/* Wat de pinautomaat de kassier wil laten weten (CCV_10b): de laatste melding onder het
 * wachtscherm en een popup als de kassier iets moet controleren.
 *
 * Mixin voor verkoop.js (toonbank en tafel) en afhalen.js. Elke statuscheck gaat door
 * verwerkPinFeedback. De melding wordt alleen vervangen door een hoger volgnummer; een
 * vraag verschijnt één keer per betaling en verdwijnt alleen als de kassier tikt. Bij een
 * aanbieder zonder meldingen (Mollie) zijn de velden leeg en verandert er niets.
 */
(function () {
    window.kassaPinFeedbackMixin = function () {
        return {
            pinMelding: '',
            _pinMeldingNr: 0,
            pinVraag: null,
            _pinVragenGezien: {},
            _pinHeeftBonnen: false,
            _pinZelfdePoging: false,

            /** Een pinstart mislukte. Geen antwoord (null) of same_attempt: de betaling kan
             *  bij de aanbieder bestaan, dus "Opnieuw" moet dezelfde sleutel sturen. */
            merkPinStartFout: function (data) {
                this._pinZelfdePoging = !data || data.same_attempt === true;
                this._lastErrorFlow = 'pin';
            },

            /** De sleutel voor "Opnieuw": dezelfde zolang de poging nog kan leven, anders vers. */
            pinSleutelVoorOpnieuw: function () {
                var houd = this._pinZelfdePoging && this._idempotencyKey;
                this._pinZelfdePoging = false;
                return houd ? this._idempotencyKey : this._genUuid();
            },

            verwerkPinFeedback: function (data) {
                if (!data) return;
                var nummer = Number(data.terminal_message_number) || 0;
                if (data.terminal_message && nummer > this._pinMeldingNr) {
                    this.pinMelding = String(data.terminal_message);
                    this._pinMeldingNr = nummer;
                }
                if (data.receipts) this._pinHeeftBonnen = true;
                if (data.questions) {
                    this.toonPinVraag(data.questions);
                } else if (this._pinHeeftBonnen && (data.state === 'paid' || data.state === 'failed')) {
                    // De uitkomst landde via een notificatie: deze check draagt de vragen
                    // dan niet. Eén keer bij de bon-API ophalen.
                    this._pinHeeftBonnen = false;
                    this._haalPinVragen();
                }
            },

            _haalPinVragen: function () {
                var self = this;
                if (typeof fetch !== 'function') return;
                fetch('/api/pin/receipt/', {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                })
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (d) { if (d && d.receipt) self.toonPinVraag(d.receipt.questions); })
                    .catch(function () { /* geen bon te lezen: dan is er niets te vragen */ });
            },

            /** Bij het begin van een nieuwe pin: de melding van de vorige hoort er niet meer. */
            resetPinMelding: function () {
                this.pinMelding = '';
                this._pinMeldingNr = 0;
                this._pinHeeftBonnen = false;
                this._pinZelfdePoging = false;
            },

            toonPinVraag: function (vraag) {
                if (!vraag || !vraag.key || this._pinVragenGezien[vraag.key]) return;
                if (!vraag.identification && !vraag.customer_signature && !vraag.merchant_signature) return;
                this._pinVragenGezien[vraag.key] = true;
                this.pinVraag = vraag;
                var self = this;
                if (this.$nextTick) {
                    this.$nextTick(function () {
                        var knop = self.$refs && self.$refs.pinVraagKnop;
                        if (knop) knop.focus();
                    });
                }
            },

            pinVraagHandtekening: function () {
                return !!(this.pinVraag && (this.pinVraag.customer_signature || this.pinVraag.merchant_signature));
            },

            sluitPinVraag: function () {
                this.pinVraag = null;
            }
        };
    };
})();
