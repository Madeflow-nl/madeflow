/* Pinbon in de kassa (CCV_9b): de bon van de laatste pin op het scherm, met herdruk.
 *
 * Mixin voor verkoop.js. De tekst komt ongewijzigd van de aanbieder (via
 * /api/pin/receipt/); de server zet bij een herdruk DUPLICAAT op regel 1. Direct na een
 * pin op de terminal heet het venster "Pinbon" en is het geen herdruk; via de link
 * "Laatste pinbon" is het er altijd een.
 */
(function () {
    window.kassaPinbonMixin = function () {
        return {
            pinbonOpen: false,
            pinbonDuplicaat: false,
            pinbonSoort: 'customer',
            pinbonTekst: '',
            pinbonLaden: false,

            /** Alleen een toestel met een CCV-terminal heeft pinbonnen. */
            heeftPinbon: function () {
                var id = this.selectedTerminalId;
                return (this.pinTerminals || []).some(function (terminal) {
                    return terminal.id === id && terminal.provider === 'ccv';
                });
            },

            openPinbon: function (duplicaat) {
                this.pinbonDuplicaat = !!duplicaat;
                this.pinbonSoort = 'customer';
                this.pinbonTekst = '';
                this.pinbonOpen = true;
                this._laadPinbon();
            },

            /** Direct na een pin op de terminal: alleen tonen als de aanbieder om een klantbon vraagt. */
            toonPinbonNaBetaling: function () {
                if (!this.heeftPinbon()) return;
                var self = this;
                this._haalPinbon('customer', false).then(function (bon) {
                    // Dezelfde vragen als in de statuscheck, voor als dat antwoord verloren ging.
                    if (bon && bon.questions && self.toonPinVraag) self.toonPinVraag(bon.questions);
                    if (!bon || !bon.print_customer_receipt) return;
                    self.pinbonDuplicaat = false;
                    self.pinbonSoort = 'customer';
                    self.pinbonTekst = bon.text;
                    self.pinbonOpen = true;
                });
            },

            kiesPinbonSoort: function (soort) {
                if (this.pinbonSoort === soort) return;
                this.pinbonSoort = soort;
                this._laadPinbon();
            },

            sluitPinbon: function () {
                this.pinbonOpen = false;
                this.pinbonTekst = '';
            },

            _laadPinbon: function () {
                var self = this;
                var soort = this.pinbonSoort;
                this.pinbonLaden = true;
                this._haalPinbon(soort, this.pinbonDuplicaat)
                    .then(function (bon) {
                        if (self.pinbonSoort !== soort) return; // intussen een ander tabblad
                        self.pinbonTekst = bon ? bon.text : '';
                    })
                    .finally(function () { self.pinbonLaden = false; });
            },

            /** Geeft de bon of null; een fout is voor de kassier hetzelfde als geen bon. */
            _haalPinbon: function (soort, duplicaat) {
                var verzoek = duplicaat
                    ? fetch('/api/pin/receipt/reprint/', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': this._csrf(),
                            'X-Requested-With': 'XMLHttpRequest'
                        },
                        credentials: 'same-origin',
                        body: JSON.stringify({ kind: soort })
                    })
                    : fetch('/api/pin/receipt/?kind=' + encodeURIComponent(soort), {
                        headers: { 'X-Requested-With': 'XMLHttpRequest' },
                        credentials: 'same-origin'
                    });
                return verzoek
                    .then(function (r) { return r.ok ? r.json() : null; })
                    .then(function (data) { return data && data.receipt ? data.receipt : null; })
                    .catch(function () { return null; });
            }
        };
    };
})();
