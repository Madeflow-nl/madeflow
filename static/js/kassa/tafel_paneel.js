/*
 * Kassa "Open tafels": de kolom rechts op het verkoopscherm.
 *
 * Een tafel is geen mandje. Deze mixin leest dezelfde payload als de
 * plattegrond (/api/tables/ via zaal.js `laadZaal`) en tekent er tegels van;
 * hij raakt het toonbankmandje nooit aan.
 *
 * De timer leeft hier en niet meer alleen in de zaal-overlay: de kolom staat
 * altijd in beeld, dus een tafel aan de bar moet oranje kunnen worden zonder dat
 * iemand iets aantikt.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaTafelPaneelMixin = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    return {
        /** Vanaf hoeveel minuten stilte een tegel de oranje rand krijgt. */
        TAFEL_STIL_GRENS: 45,

        tafelsTimer: null,
        /** Uitleg in de kolomkop na een tik op een vrije tafel in de Zaal. */
        zaalHint: '',
        /** Alleen bij de allereerste laadbeurt een skelet, niet bij elke verversing. */
        tafelsEersteKeer: true,
        /** Tikken aan tafel die nog onderweg zijn of in de rij wachten. */
        _tafelTikken: 0,
        _tafelTikRij: null,
        _tafelTikGelukt: false,

        /** Start de gedeelde verversing zodra het verkoopscherm staat. */
        startTafelKolom: function () {
            var self = this;
            if (this.tafelsTimer) return;
            this.laadOpenTafels();
            this.tafelsTimer = window.setInterval(function () {
                // Niet verversen midden in een boeking of terwijl de zaal
                // bewerkt wordt: dan zou het beeld onder de vinger verspringen.
                if (self.zaalEdit || self.zaalBezig || self.zaalVraag) return;
                self.laadOpenTafels();
            }, 30000);
            window.addEventListener('pagehide', function () { self.stopTafelKolom(); });
        },

        stopTafelKolom: function () {
            if (this.tafelsTimer) {
                window.clearInterval(this.tafelsTimer);
                this.tafelsTimer = null;
            }
        },

        /** Eén payload voor kolom en kaart; laadZaal zet zaalTafels en zaalFout. */
        laadOpenTafels: function () {
            var self = this;
            return this.laadZaal().finally(function () {
                self.tafelsEersteKeer = false;
            });
        },

        /** Schuifpaneel met open tafels (tablet), geopend vanuit de smalle balk. */
        tafelsPaneelOpen: false,

        /* --- Afgeleide staat --- */

        /** De bezette tafels, langst stil bovenaan (die wacht het langst). */
        get openTafels() {
            var bezet = (this.zaalTafels || []).filter(function (t) { return t.bezet; });
            return bezet.concat(this.zaalBalie || []).sort(function (a, b) {
                return (b.stil_minuten || 0) - (a.stil_minuten || 0);
            });
        },

        /** Skelet alleen bij de eerste laadbeurt; daarna blijft de kolom staan. */
        get tafelsSkelet() {
            return this.tafelsEersteKeer && this.zaalLaden;
        },

        /** Wat er in totaal nog binnen moet komen; de voet van de kolom. */
        get openTafelsBedrag() {
            var som = this.openTafels.reduce(function (s, t) {
                return s + parseFloat(t.bedrag || '0');
            }, 0);
            return this.formatPrice(som);
        },

        /* --- Per tegel --- */

        isLangStil: function (t) {
            return (t.stil_minuten || 0) >= this.TAFEL_STIL_GRENS;
        },

        tegelStil: function (t) {
            return zin(gettext('%(minuten)s min stil'), { minuten: t.stil_minuten || 0 });
        },

        /** "2x Koffie · 1x Appeltaart · +3 meer"; leeg bij een oude payload. */
        tegelRegels: function (t) {
            var kort = t.regels_kort;
            if (!kort || !kort.length) return '';
            return kort.join(' · ');
        },

        /** Welke tafel op dit moment in het paneel open staat. */
        isOpenTafel: function (t) {
            return !!this.zaalActief && this.zaalActief.id === t.id;
        },

        /* --- Een tafel openen en sluiten ------------------------------- */

        /**
         * Open een tafel in het paneel.
         *
         * Een tafel is geen mandje: dit laadt niets in orderLines en wist niets.
         * Staat er een toonbankmandje klaar, dan zegt een toast dat het bewaard
         * blijft, zodat de bediening niet denkt dat het weg is.
         *
         * Altijd eerst een verse stand van de server: een andere kassa kan de
         * tafel net hebben afgerekend.
         */
        openTafel: function (t) {
            var self = this;
            this.zaalHint = '';
            return this.laadZaal().then(function () {
                var vers = self._verseTafel(t.id);
                if (!vers || !vers.bezet) {
                    if (window.showToast) {
                        window.showToast('error', zin(gettext('%(naam)s is inmiddels vrij.'), { naam: t.naam }));
                    }
                    return;
                }
                // Nooit blijven hangen in het splits- of fooi-scherm van de vorige tafel.
                self.rekTerug();
                self.zaalActief = vers;
                self.rekLaadRegels();
                self._meldMandjeBewaard(vers);
            });
        },

        /** Van de Zaal-tab terug naar de Kassa-tab om bij te bestellen. */
        naarKassaTab: function () {
            window.dispatchEvent(new CustomEvent('kassa:ga-naar-kassa'));
        },

        /** Sluiten geeft het toonbankmandje terug; het stond er de hele tijd. */
        sluitTafel: function () {
            if (this.tafelBetaaltAl()) return;
            this.zaalActief = null;
            this.rekTerug();
        },

        /** Toast bij het openen: het mandje is bewaard, niet weg. */
        _meldMandjeBewaard: function (tafel) {
            var regels = (this.orderLines || []).length;
            if (!regels || !window.showToast) return;
            window.showToast(
                'success',
                zin(gettext('%(naam)s geopend. Mandje bewaard: %(aantal)s regel(s) · %(bedrag)s'), {
                    naam: tafel.naam,
                    aantal: regels,
                    bedrag: this.formatPrice(this.orderTotal)
                })
            );
        },

        /* --- Aanslaan is bijbestellen ---------------------------------- */

        /**
         * Een aangetikt product gaat naar de open tafel, niet in het mandje.
         *
         * Eén regel per tik met een eigen idempotentie-sleutel: komt dezelfde tik
         * twee keer aan (netwerk-retry), dan boekt de server hem één keer. Elke tik
         * telt: tikt iemand terwijl de vorige nog onderweg is, dan wacht die tik
         * in de rij en gaat daarna, op volgorde. Zolang de rij loopt staat het
         * paneel op "bezig", zodat afrekenen of splitsen niet tussendoor kan.
         * Loopt er een andere boeking (afrekenen, splitsen), dan telt de tik niet.
         */
        voegToeAanTafel: function (detail) {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || !detail) return;
            if (this.zaalBezig && !this._tafelTikken) return;
            var regel = this._tafelRegelUit(detail);
            if (!regel) return;
            var sleutel = this._uuid();
            this._tafelTikken = (this._tafelTikken || 0) + 1;
            this.zaalBezig = true;
            var vorige = this._tafelTikRij || Promise.resolve();
            var deze = vorige.then(function () {
                return self._postZaal('/api/tables/add/', {
                    table_id: tafel.id,
                    lines: [regel],
                    idempotency_key: sleutel
                });
            }).then(function (res) {
                self._tafelTikken -= 1;
                if (res.ok) {
                    self._tafelTikGelukt = true;
                    if (window.kassaTik) window.kassaTik.gelukt(detail.productId);
                } else if (window.showToast) {
                    window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                }
                if (self._tafelTikken > 0) return;  // de laatste tik in de rij ververst
                var verversen = self._tafelTikGelukt;
                self.zaalBezig = false;
                self._tafelTikRij = null;
                self._tafelTikGelukt = false;
                if (!verversen) return;
                self.laadZaal().then(function () {
                    self._rekVerversActief();
                    if (self.zaalActief) self.rekLaadRegels();
                });
            });
            this._tafelTikRij = deze;
            return deze;
        },

        /** Eén picker-regel in de vorm die /api/tables/add/ verwacht. */
        _tafelRegelUit: function (detail) {
            if (detail.isFree) {
                var bedrag = parseFloat(detail.freeAmount) || 0;
                if (bedrag <= 0) return null;
                var vrij = {
                    free_amount: detail.freeAmount,
                    quantity: detail.qty || 1,
                    description: detail.description || ''
                };
                if (detail.presetId !== null && detail.presetId !== undefined) {
                    vrij.preset_id = detail.presetId;
                }
                if (detail.vatCategoryId !== null && detail.vatCategoryId !== undefined) {
                    vrij.vat_category_id = detail.vatCategoryId;
                }
                return vrij;
            }
            if (!detail.productId || !detail.qty) return null;
            var tekst = (detail.customText || '').trim();
            var rij = {
                product_id: detail.variantId || detail.productId,
                quantity: detail.qty,
                keuzes: detail.keuzes && detail.keuzes.length ? detail.keuzes : undefined,
                selected_option_ids: detail.keuzes && detail.keuzes.length ? undefined : detail.optionIds || []
            };
            if (tekst) rij.custom_text = tekst;
            return rij;
        },

        /* --- "Tafel opslaan": het mandje op een echte tafel zetten ------
         *
         * Tot v4 parkeerde deze knop het mandje als los kladje (HeldCart). Nu
         * doet hij wat de naam zegt: hij zet de bestelling op een zaaltafel.
         * Vrij is openen, bezet is erbij zetten; beide via stuurNaarTafel, dat
         * de idempotentie-sleutel en de botsing met een andere kassa al regelt.
         */

        saveTableOpen: false,

        /**
         * Verse tafels ophalen, en er zes maken als de zaal nog leeg is.
         *
         * Dat laatste via een POST en niet via de lijst-GET: die pollt elke 30
         * seconden, en data aanmaken op een poll zou de eigenaar die zijn zaal
         * leegmaakt om hem opnieuw te tekenen stil overrulen. Hier is het een
         * expliciete handeling: je wilt een tafel kiezen, dus er moeten tafels zijn.
         */
        openSaveTable: function () {
            var self = this;
            if (!this.orderLines.length) {
                if (window.showToast) window.showToast('error', gettext('Het mandje is leeg.'));
                return;
            }
            this.saveTableOpen = true;
            this.zaalLaden = true;
            return this._postZaal('/api/tables/standaardrij/', {}).then(function (res) {
                if (res.ok && res.data && res.data.tafels) {
                    self.zaalTafels = res.data.tafels;
                    self.zaalLaden = false;
                    return;
                }
                return self.laadZaal();
            });
        },

        closeSaveTable: function () {
            this.saveTableOpen = false;
        },

        /** Zet het hele mandje op deze tafel en sluit de keuze. */
        saveTable: function (t) {
            if (this.zaalBezig) return;
            this.saveTableOpen = false;
            this.stuurNaarTafel(t);
        },

        /** Wat er op een tafelknop in de keuze staat. */
        opslaanLabel: function (t) {
            return t.bezet
                ? zin(gettext('%(bedrag)s - erbij zetten'), { bedrag: this.zaalBedrag(t.bedrag) })
                : zin(gettext('%(seats)s pers. - vrij'), { seats: t.seats });
        },

        /* --- Betalen aan tafel: QR en Bitcoin --------------------------
         *
         * Dezelfde betaalwijzen als aan de toonbank, maar met het vangnet van
         * een tafel: de order blijft not_paid en de tafel bezet tot de webhook
         * binnen is. Er loopt er hoogstens een tegelijk.
         */

        zaalQr: null,        // {order_id, qr, bedrag} zolang de QR op het scherm staat
        zaalBitcoin: null,   // idem voor Lightning
        _tafelPoll: null,

        /** Loopt er een betaling op deze tafel? Dan geen tweede weg openen. */
        tafelBetaaltAl: function () {
            return !!(this.zaalPin || this.zaalQr || this.zaalBitcoin);
        },

        startTafelQr: function (bedrag) {
            return this._startTafelBetaling('/api/tables/qr/start/', 'zaalQr', bedrag);
        },

        startTafelBitcoin: function (bedrag) {
            return this._startTafelBetaling('/api/tables/bitcoin/start/', 'zaalBitcoin', bedrag);
        },

        afbrekenTafelQr: function () {
            return this._afbrekenTafelBetaling('/api/tables/qr/cancel/', 'zaalQr');
        },

        afbrekenTafelBitcoin: function () {
            return this._afbrekenTafelBetaling('/api/tables/bitcoin/cancel/', 'zaalBitcoin');
        },

        _startTafelBetaling: function (url, veld, bedrag) {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || this.zaalBezig || this.tafelBetaaltAl()) return;
            this.zaalBezig = true;
            var body = { table_id: tafel.id };
            if (bedrag) body.amount = bedrag;
            return this._postZaal(url, body)
                .finally(function () { self.zaalBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                        }
                        return;
                    }
                    self[veld] = res.data;
                    self.rekStand = veld === 'zaalQr' ? 'qr' : 'bitcoin';
                    self._startTafelPoll(tafel);
                });
        },

        _afbrekenTafelBetaling: function (url, veld) {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel) return;
            this._stopTafelPoll();
            return this._postZaal(url, { table_id: tafel.id }).then(function (res) {
                if (!res.ok && window.showToast) {
                    window.showToast('error', self._errText(res.data) || gettext('Afbreken mislukt.'));
                }
                self[veld] = null;
                self.rekTerug();
                self.laadZaal().then(function () { self._rekVerversActief(); });
            });
        },

        /**
         * Wachten tot de webhook binnen is.
         *
         * De server is de waarheid: pas als de order op betaald staat geven we de
         * tafel op. Breekt de gast af, dan blijft de tafel gewoon bezet, net als
         * bij een afgebroken terminal-pin.
         */
        _startTafelPoll: function (tafel) {
            var self = this;
            var betaling = this.zaalQr || this.zaalBitcoin;
            if (!betaling) return;
            this._stopTafelPoll();
            this._tafelPoll = window.setInterval(function () {
                fetch('/api/qr/status/?order_id=' + encodeURIComponent(betaling.order_id), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                }).then(function (r) { return r.ok ? r.json() : null; })
                  .then(function (data) {
                      if (!data) return;
                      if (data.state === 'paid') {
                          if (self.bonToonVerkocht) self.bonToonVerkocht(betaling.order_id);
                          self._tafelBetalingKlaar(tafel, 'success', zin(gettext('%(naam)s afgerekend'), { naam: tafel.naam }));
                      } else if (data.state === 'part_paid') {
                          self._stopTafelPoll();
                          self.zaalQr = null;
                          self.zaalBitcoin = null;
                          self._deelBinnen();
                      } else if (data.state === 'failed') {
                          self._tafelBetalingKlaar(
                              tafel, 'error', gettext('Betaling mislukt of verlopen; de tafel staat er nog.')
                          );
                      }
                  }).catch(function () { /* poll faalt stil; volgende tick probeert opnieuw */ });
            }, 2500);
        },

        _tafelBetalingKlaar: function (tafel, soort, melding) {
            var self = this;
            this._stopTafelPoll();
            this.zaalQr = null;
            this.zaalBitcoin = null;
            this.rekTerug();
            this.laadZaal().then(function () { self._rekVerversActief(); });
            if (window.showToast) window.showToast(soort, melding);
        },

        _stopTafelPoll: function () {
            if (this._tafelPoll) {
                window.clearInterval(this._tafelPoll);
                this._tafelPoll = null;
            }
        },

        /* --- Corrigeren vanuit het paneel ------------------------------ */

        /**
         * Tik op een regel met keuzelijsten: het keuzeblad opent met de keuzes van die regel
         * (PLAN_KEUZELIJSTEN T6). Opslaan vervangt de regel op de server; een regel die al naar
         * de keuken of bar is, blijft staan (zet een nieuwe regel bij).
         */
        tafelKeuzes: function (regel) {
            var self = this;
            if (!regel.keuzelijsten || !regel.keuzelijsten.length) return;
            if (this.rekBezig || !this.zaalActief || !window.keuzebladTafel) return;
            if (!regel.bewerkbaar) {
                if (window.showToast) {
                    window.showToast('error', gettext('Deze regel is al naar de keuken of bar. Zet een nieuwe regel bij.'));
                }
                return;
            }
            window.keuzebladTafel(regel, function (uit) {
                if (self._zelfdeKeuzes(regel.keuzes, uit.keuzes)) return;
                self.rekBezig = true;
                return self._postZaal('/api/tables/line-keuzes/', {
                    table_id: self.zaalActief.id,
                    line_id: regel.line_id,
                    keuzes: uit.keuzes,
                    idempotency_key: self._uuid()
                })
                    .finally(function () { self.rekBezig = false; })
                    .then(function (res) {
                        if (!res.ok && window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                        }
                        self.rekLaadRegels();
                    });
            });
        },

        _zelfdeKeuzes: function (a, b) {
            function sleutel(lijst) {
                return (lijst || []).map(function (k) { return k.keuze_id + 'x' + k.aantal; }).sort().join(',');
            }
            return sleutel(a) === sleutel(b);
        },

        /** Plus of min op een regel; boekt meteen, zonder aparte bewaar-knop. */
        tafelStepper: function (regel, stap) {
            return this._corrigeer(regel, stap);
        },

        /** Kruisje: de regel gaat van de tafel af. */
        tafelRegelWeg: function (regel) {
            return this._corrigeer(regel, -regel.aantal);
        },

        /**
         * Een regel bijstellen op de VERSE rekening.
         *
         * edit_table_lines vervangt de hele regelset: wat niet meegestuurd wordt
         * verdwijnt. rekRegels is geladen toen de tafel openging, dus met die
         * momentopname zou een tik op min de bijbestelling van een tweede tablet
         * stil wissen. Daarom eerst opnieuw lezen, dan de wijziging daarop
         * toepassen, dan pas schrijven.
         */
        _corrigeer: function (regel, stap) {
            var self = this;
            if (this.rekBezig || !this.zaalActief) return;
            this.rekBezig = true;
            return this._postZaal('/api/tables/receipt/', { table_id: this.zaalActief.id })
                .finally(function () { self.rekBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                        }
                        return;
                    }
                    self.rekRegels = (res.data.regels || []).map(function (r, i) {
                        return { naam: r.naam, aantal: r.aantal, bedrag: r.bedrag,
                                 line_id: r.line_id || null, index: i,
                                 // Keuzeblad (ADR-0025): lijsten en keuzes van de regel.
                                 keuzelijsten: r.keuzelijsten || [], keuzes: r.keuzes || [],
                                 keuze_tekst: r.keuze_tekst || '', bewerkbaar: r.bewerkbaar !== false,
                                 verzonden: !!r.verzonden };
                    });
                    var vers = null;
                    for (var i = 0; i < self.rekRegels.length; i++) {
                        if (self.rekRegels[i].line_id === regel.line_id) { vers = self.rekRegels[i]; }
                    }
                    if (vers === null) {
                        if (window.showToast) {
                            window.showToast('error', gettext('Die regel staat niet meer op de tafel.'));
                        }
                        return;
                    }
                    self.rekAantalBij(vers, stap);
                    return self.rekBewaarRegels();
                });
        }
    };
};

/* Aantal bezette tafels voor de teller op de Zaal-tab in de kop (PLAN_KASSA_ZOALS_DE_DEMO,
 * COMMIT_03). De kop staat buiten de verkoop-root; die zet het aantal hier neer (x-effect). */
document.addEventListener('alpine:init', function () {
    window.Alpine.store('kassaTafels', { open: 0 });
});
