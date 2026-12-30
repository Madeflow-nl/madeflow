/*
 * Kassa: het venster Splitsen, aan tafel en aan de toonbank. Bedrag intikken,
 * betaalwijze kiezen; wat overblijft staat daarna als "Nog te betalen" en kan
 * opnieuw gesplitst worden.
 *
 * Aan de toonbank wordt het mandje bij het eerste deel een tijdelijke balierekening
 * (services/balierekening.py): vanaf dan is het gewoon een tafel.
 *
 * Leunt op rekBedrag/rekSplits (zaal_rekening.js), startTafelPin (zaal.js) en
 * startTafelQr/startTafelBitcoin (tafel_paneel.js). De server bewaakt het bedrag.
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaSplitsenMixin = function () {
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function centen(tekst) {
        return Math.round((parseFloat(String(tekst || '0').replace(',', '.')) || 0) * 100);
    }

    return {
        splitsOpen: false,
        teruggeefOpen: false,

        /** Waar het deel van af gaat, in centen: de rekening, of het mandje. */
        splitsTotaal: function () {
            return centen(this.zaalActief ? this.zaalActief.bedrag : this.orderTotal);
        },

        openSplitsen: function () {
            if (this.zaalActief ? this.tafelBetaaltAl() : !this.orderLines.length) return;
            this.rekBedrag = '';
            this.splitsOpen = true;
        },

        sluitSplitsen: function () {
            this.splitsOpen = false;
        },

        splitsToets: function (toets) {
            var b = String(this.rekBedrag || '');
            if (toets === 'back') this.rekBedrag = b.slice(0, -1);
            else if (toets === ',') { if (b.indexOf(',') < 0) this.rekBedrag = (b || '0') + ','; }
            else if (!/,\d\d$/.test(b) && b.length < 8) this.rekBedrag = b + toets;
        },

        /** Wat er na dit deel nog te betalen is, in centen. */
        splitsRest: function () {
            return Math.max(0, this.splitsTotaal() - centen(this.rekBedrag));
        },

        /** Een deel is meer dan niets en minder dan alles. */
        splitsGeldig: function () {
            var deel = centen(this.rekBedrag);
            return deel > 0 && deel < this.splitsTotaal();
        },

        splitsBetaal: function (weg) {
            var self = this;
            if (!this.splitsGeldig() || this.zaalBezig || this.rekBezig || this.paying) return;
            var bedrag = (centen(this.rekBedrag) / 100).toFixed(2);
            this.splitsOpen = false;
            // Cadeaubon: eerst de code en het saldo; de balierekening opent pas bij het betalen.
            if (weg === 'cadeaubon') return this.openCadeaubon(bedrag);
            if (this.zaalActief) return this._splitsDeel(weg, bedrag);
            return this._openBalie().then(function (gelukt) {
                if (gelukt) return self._splitsDeel(weg, bedrag);
            });
        },

        _splitsDeel: function (weg, bedrag) {
            if (weg === 'qr') return this.startTafelQr(bedrag);
            if (weg === 'bitcoin') return this.startTafelBitcoin(bedrag);
            if (weg === 'pin' && this.heeftTerminal()) return this.startTafelPin(bedrag);
            this.rekBedrag = bedrag;
            return this.rekSplits(weg);
        },

        /** Toonbank: het mandje wordt een balierekening. Pas daarna gaat het mandje leeg. */
        _openBalie: function () {
            var self = this;
            this.paying = true;
            return this._postZaal('/api/balie/open/', this.metKorting(this.metLosseBon({
                lines: this.cartLinesPayload(),
                receipt_email: this.receiptEmail || '',
                idempotency_key: this._idempotencyKey || this._uuid()
            }))).finally(function () { self.paying = false; }).then(function (res) {
                if (!res.ok || !res.data.tafel) {
                    if (window.showToast) {
                        window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                    }
                    return false;
                }
                self.newSale();
                self.rekTerug();
                self.zaalActief = res.data.tafel;
                self.rekStand = 'betalen';
                self.cartOpen = true;
                self.rekLaadRegels();
                return true;
            });
        },

        /* --- De klant maakt het niet af: contant teruggeven ------------- */

        /** Wat er van deze rekening met een cadeaubon betaald is (gaat terug op de bon), in euro. */
        terugOpBon: function (tafel) {
            var delen = (tafel && tafel.betalingen) || [];
            var som = 0;
            for (var i = 0; i < delen.length; i++) {
                if (delen[i].soort === 'cadeaubon') som += centen(delen[i].bedrag);
            }
            return som / 100;
        },

        /** Wat er contant uit de kassalade teruggaat: alles wat betaald is, min het bondeel. */
        terugContant: function (tafel) {
            return Math.max(0, centen(tafel && tafel.al_betaald) - Math.round(this.terugOpBon(tafel) * 100)) / 100;
        },

        openTeruggeven: function () {
            var self = this;
            if (!this.zaalActief || this.zaalBezig || this.tafelBetaaltAl()) return;
            // Verse stand: het bedrag in het venster is het bedrag dat uit de lade gaat.
            return this.laadZaal().then(function () {
                self._rekVerversActief();
                if (self.zaalActief) self.teruggeefOpen = true;
            });
        },

        geefTerug: function () {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || this.zaalBezig) return;
            this.zaalBezig = true;
            return this._postZaal('/api/balie/teruggeven/', { table_id: tafel.id, bedrag: tafel.al_betaald })
                .finally(function () { self.zaalBezig = false; })
                .then(function (res) {
                    self.teruggeefOpen = false;
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                        }
                        return self.laadZaal().then(function () { self._rekVerversActief(); });
                    }
                    self.zaalActief = null;
                    self.rekTerug();
                    self.laadZaal();
                    if (window.showToast) window.showToast('success', gettext('Verkoop vervallen'));
                });
        }
    };
};
