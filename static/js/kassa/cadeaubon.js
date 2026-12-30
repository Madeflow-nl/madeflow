/*
 * Kassa: het venster Cadeaubon. Code scannen of tikken, saldo zien, betalen.
 *
 * Dekt de bon alles, dan rondt één tik de verkoop af en blijft de rest op de bon. Dekt hij
 * een deel, dan gaat de bon leeg en staat de rest als "Nog te betalen", zoals bij splitsen.
 * Aan de toonbank wordt het mandje daarvoor een balierekening (splitsen.js, _openBalie).
 *
 * Het scherm rekent alleen voor de weergave; de server bewaakt saldo en bedrag
 * (kassa/services/cadeaubon.py). Leunt op _postZaal, zaalBedrag en _deelBinnen
 * (zaal_rekening.js) en op _openBalie (splitsen.js).
 * Safari 14-safe: var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaCadeaubonMixin = function () {
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function centen(tekst) {
        return Math.round((parseFloat(String(tekst || '0').replace(',', '.')) || 0) * 100);
    }

    function zin(tekst, waarden) {
        Object.keys(waarden).forEach(function (naam) {
            tekst = tekst.split('%(' + naam + ')s').join(waarden[naam]);
        });
        return tekst;
    }

    return {
        bonOpen: false,
        bonCode: '',
        bonMelding: '',
        bonBezig: false,
        bonSaldo: null,   // centen, null zolang er geen bon gevonden is
        bonTail: '',
        bonTarief: '',
        bonMax: null,
        bonDeel: null,    // centen: het gekozen deel uit het venster Splitsen, of null

        bonVerkocht: [],  // de bonnen uit de laatst afgeronde verkoop: {code, bedrag, geldig_tot}
        bonVerkochtOrder: null,  // de verkoop waar ze bij horen (voor opnieuw printen)

        /**
         * Na een afgeronde verkoop: zat er een cadeaubon in, toon dan de code(s).
         * Alleen als het venster op de pagina staat (cadeaubonnen aan); een fout hier mag
         * de verkoop nooit storen, de code staat ook op de geprinte bon en in de backoffice.
         */
        bonToonVerkocht: function (orderId, meldLeeg) {
            var self = this;
            if (!orderId || !document.getElementById('k-cadeaubon-aan')) return Promise.resolve();
            // Zolang de codes onderweg zijn wacht het vergrendelen (autolock.js), ook bij een
            // trage verbinding: anders ging de kassa op slot vóór het codevenster er was.
            document.body.setAttribute('data-bon-ophalen', '1');
            return fetch('/api/cadeaubon/verkocht/?order_id=' + encodeURIComponent(orderId), {
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                credentials: 'same-origin'
            }).then(function (r) { return r.ok ? r.json() : null; })
              .then(function (data) {
                  if (data && data.bonnen && data.bonnen.length) {
                      self.bonVerkochtOrder = orderId;
                      self.bonVerkocht = data.bonnen;
                  } else if (meldLeeg && window.showToast) {
                      // Vanuit Geschiedenis: zeg het als er niets te tonen is.
                      window.showToast('error', gettext('Geen cadeaubon te tonen: niet in deze verkoop, of langer dan een dag geleden.'));
                  }
              }).catch(function () { /* geen verbinding: de bon staat op de print */ })
              .then(function () { document.body.removeAttribute('data-bon-ophalen'); });
        },

        sluitBonVerkocht: function () {
            this.bonVerkocht = [];
        },

        /** Een bedrag uit de server ("25.00") als "€ 25,00"; ook buiten het verkoopscherm. */
        bonEuroTekst: function (bedrag) {
            return '€ ' + (parseFloat(bedrag) || 0).toFixed(2).replace('.', ',');
        },

        /** Zit er een cadeaubon in het mandje (product of vrije-verkoopknop)? */
        bonInMandje: function () {
            var el = document.getElementById('kassa-cadeaubon-regels');
            var regels = { producten: [], knoppen: [] };
            try { if (el) regels = JSON.parse(el.textContent); } catch (e) { /* leeg laten */ }
            var mand = this.orderLines || [];
            for (var i = 0; i < mand.length; i++) {
                if (mand[i].productId && regels.producten.indexOf(mand[i].productId) >= 0) return true;
                if (mand[i].presetId && regels.knoppen.indexOf(mand[i].presetId) >= 0) return true;
            }
            return false;
        },

        bonOnline: function () {
            return typeof navigator === 'undefined' || navigator.onLine !== false;
        },

        /** Wat er nog te betalen is, in centen: de rekening, of het mandje. */
        bonTeBetalen: function () {
            return centen(this.zaalActief ? this.zaalActief.bedrag : this.orderTotal);
        },

        /*
         * Haken voor waar de bon op betaalt. Standaard: tafel of balierekening (toonbank).
         * Afhalen vervangt ze (afhaal_cadeaubon.js) en betaalt op de afhaalbestelling.
         */
        _bonKanOpen: function () {
            return this.zaalActief ? !this.tafelBetaaltAl() : this.orderLines.length > 0;
        },

        /** Waar de saldovraag over gaat (voor het maximum van een enkelvoudige bon). */
        _bonDoel: function (vraag) {
            if (this.zaalActief) vraag.table_id = this.zaalActief.id;
            return vraag;
        },

        _bonPost: function (url, body) {
            return this._postZaal(url, body);
        },

        /** Wissel in; geeft het antwoord, of null als er geen rekening kwam. */
        _bonInwissel: function (code, bedrag) {
            var self = this;
            var klaar = this.zaalActief ? Promise.resolve(true) : this._openBalie();
            return klaar.then(function (gelukt) {
                if (!gelukt || !self.zaalActief) return null;
                return self._postZaal('/api/cadeaubon/inwisselen/', {
                    table_id: self.zaalActief.id, code: code, amount: bedrag
                });
            });
        },

        /** Ingewisseld: alles betaald (data.klaar) of een deel, met data.openstaand. */
        _bonIngewisseld: function (data) {
            if (data.klaar) {
                this.zaalActief = null;
                this.rekTerug();
                this.laadZaal();
                if (window.showToast) {
                    window.showToast('success', zin(
                        gettext('Betaald met cadeaubon. Nog %(bedrag)s op de bon.'),
                        { bedrag: this.zaalBedrag(data.bon_saldo) }
                    ));
                }
                return;
            }
            this._deelBinnen(data.openstaand);
        },

        openCadeaubon: function (deel) {
            if (!this._bonKanOpen()) return;
            if (!this.bonOnline()) {
                if (window.showToast) {
                    window.showToast('error', gettext('Geen verbinding: een cadeaubon inwisselen kan alleen online.'));
                }
                return;
            }
            this.bonCode = '';
            this.bonMelding = '';
            this.bonSaldo = null;
            this.bonTail = '';
            this.bonTarief = '';
            this.bonMax = null;
            this.bonDeel = deel ? centen(deel) : null;
            this.bonOpen = true;
        },

        /** Vanuit het veld Actiecode: dit is een bon, dus door naar het bonvenster. */
        openCadeaubonMetCode: function (code) {
            if (this.sluitKorting) this.sluitKorting();
            this.openCadeaubon();
            if (!this.bonOpen) return Promise.resolve();
            this.bonCode = code;
            return this.bonZoek();
        },

        sluitCadeaubon: function () {
            if (!this.bonBezig) this.bonOpen = false;
        },

        /** Een bon voor één btw-tarief (enkelvoudig) betaalt alleen producten van dat tarief. */
        bonTariefTekst: function () {
            return this.bonTarief
                ? zin(gettext('Deze bon geldt alleen voor producten met %(tarief)s btw.'), { tarief: this.bonTarief })
                : '';
        },

        bonGevonden: function () {
            return this.bonSaldo !== null;
        },

        /** Een andere code tikken wist de gevonden bon. */
        bonCodeGewijzigd: function () {
            this.bonSaldo = null;
            this.bonMelding = '';
        },

        bonZoek: function () {
            var self = this;
            var code = (this.bonCode || '').trim().toUpperCase();
            if (!code || this.bonBezig) return Promise.resolve();
            this.bonBezig = true;
            this.bonMelding = '';
            this.bonSaldo = null;
            var vraag = this._bonDoel({ code: code });
            return this._bonPost('/api/cadeaubon/saldo/', vraag).then(function (res) {
                if (!res.ok) {
                    self.bonMelding = self._errText(res.data) || gettext('Dat lukte niet.');
                    return;
                }
                self.bonCode = code;
                self.bonSaldo = centen(res.data.saldo);
                self.bonTail = res.data.bon || '';
                self.bonTarief = res.data.tarief || '';
                self.bonMax = res.data.max_bedrag ? centen(res.data.max_bedrag) : null;
            }).catch(function () {
                self.bonMelding = gettext('Geen verbinding. Probeer het opnieuw.');
            }).finally(function () { self.bonBezig = false; });
        },

        /** Wat er nu van de bon af gaat, in centen: het gekozen deel of alles, hooguit het saldo. */
        bonBedrag: function () {
            var gewenst = this.bonDeel !== null ? this.bonDeel : this.bonTeBetalen();
            var max = this.bonMax !== null ? this.bonMax : Infinity;
            return Math.max(0, Math.min(this.bonSaldo || 0, gewenst, this.bonTeBetalen(), max));
        },

        bonDektAlles: function () {
            return this.bonGevonden() && this.bonBedrag() >= this.bonTeBetalen();
        },

        _bonEuro: function (cent) {
            return this.zaalBedrag((cent / 100).toFixed(2));
        },

        bonKnopTekst: function () {
            var bedrag = this._bonEuro(this.bonBedrag());
            return this.bonDektAlles()
                ? zin(gettext('Betaal %(bedrag)s met de bon'), { bedrag: bedrag })
                : zin(gettext('Gebruik %(bedrag)s van de bon'), { bedrag: bedrag });
        },

        bonUitleg: function () {
            var opBon = (this.bonSaldo || 0) - this.bonBedrag();
            var rest = this.bonTeBetalen() - this.bonBedrag();
            if (this.bonDektAlles()) {
                return opBon > 0
                    ? zin(gettext('Daarna staat er nog %(bedrag)s op de bon.'), { bedrag: this._bonEuro(opBon) })
                    : gettext('De bon is daarna leeg.');
            }
            var na = opBon > 0
                ? zin(gettext('Daarna staat er nog %(bedrag)s op de bon.'), { bedrag: this._bonEuro(opBon) })
                : gettext('De bon is daarna leeg.');
            return na + ' ' + zin(
                gettext('Er blijft %(bedrag)s te betalen met pin, contant of QR.'),
                { bedrag: this._bonEuro(rest) }
            );
        },

        bonBetaal: function () {
            var self = this;
            if (!this.bonGevonden() || this.bonBezig || this.bonBedrag() <= 0) return Promise.resolve();
            if (this.zaalBezig || this.rekBezig || this.paying || this.busy) return Promise.resolve();
            var bedrag = (this.bonBedrag() / 100).toFixed(2);
            var code = this.bonCode;
            this.bonBezig = true;
            return this._bonInwissel(code, bedrag).then(function (res) {
                if (res === null) { self.bonOpen = false; return; }
                if (!res.ok) {
                    self.bonMelding = self._errText(res.data) || gettext('Inwisselen mislukt.');
                    return;
                }
                self.bonOpen = false;
                self._bonIngewisseld(res.data);
            }).catch(function () {
                self.bonMelding = gettext('Geen verbinding. Probeer het opnieuw.');
            }).finally(function () { self.bonBezig = false; });
        }
    };
};
