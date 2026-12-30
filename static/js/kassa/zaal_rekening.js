/*
 * Kassa "zaal": alles wat je met de rekening van een lopende tafel doet.
 *
 * Corrigeren (aantal aanpassen, regel eraf), splitsen (een gast betaalt zijn
 * deel), fooi, de bon tonen of mailen, en het gezelschap verhuizen naar een
 * andere tafel. Het afrekenen zelf en de plattegrond staan in zaal.js.
 *
 * Wordt net als de andere mixins in window.kassaVerkoop gemerged, dus `this` is
 * hetzelfde object; de staat (zaalActief, zaalTafels) woont in zaal.js.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaZaalRekeningMixin = function () {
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

    return {
        rekStand: 'afrekenen',   // afrekenen | betalen | fooi | bon | meer
        zaalVerhuis: null,       // {van, doel} zolang de kaart in verhuis-stand staat
        rekRegels: [],           // regels van de tafel tijdens het corrigeren
        rekBedrag: '',           // invoer voor het venster Splitsen of fooi
        rekEmail: '',
        rekBon: null,
        rekBezig: false,
        tafelGekozen: null,      // bonregel van de tafel waarvan de aantal-knop open staat
        annuleerOpen: false,     // het venster Tafel annuleren (alleen de eigenaar ziet de knop)
        annuleerReden: '',

        /** Terug naar de knoppen van de afreken-sheet. */
        rekTerug: function () {
            this.rekStand = 'afrekenen';
            this.rekBedrag = '';
            this.rekBon = null;
            // Een open annuleervenster hoort bij de tafel waarop het geopend is:
            // bij elke tafelwissel dicht (openTafel roept rekTerug aan).
            this.annuleerOpen = false;
            this.annuleerReden = '';
        },

        /** Open een van de deelschermen van de rekening. */
        rekOpen: function (stand) {
            this.rekStand = stand;
            this.rekBedrag = '';
            if (stand === 'regels') this.rekLaadRegels();
            if (stand === 'bon') this.rekLaadBon('');
        },

        /* --- Tafel annuleren (eigenaar; de server-gate op /api/tables/cancel/ is leidend) --- */

        /**
         * Eerst een verse stand: het bedrag in het venster moet het bedrag zijn dat
         * vervalt. Een ander apparaat kan intussen hebben bijbesteld; de server
         * weigert bovendien als het meegestuurde bedrag niet meer klopt.
         */
        annuleerOpenen: function () {
            var self = this;
            if (!this.zaalActief || this.zaalBezig) return;
            this.annuleerReden = '';
            this.laadZaal().then(function () {
                self._rekVerversActief();
                if (self.zaalActief) self.annuleerOpen = true;
            });
        },

        annuleerSluit: function () {
            this.annuleerOpen = false;
            this.annuleerReden = '';
        },

        /** De open bestelling vervalt en de tafel is vrij; de reden blijft bewaard. */
        annuleerTafel: function () {
            var self = this;
            var tafel = this.zaalActief;
            var reden = (this.annuleerReden || '').trim();
            if (!tafel || !reden || this.zaalBezig) return;
            this.zaalBezig = true;
            this._postZaal('/api/tables/cancel/', {
                table_id: tafel.id, order_id: tafel.order_id, bedrag: tafel.bedrag, reden: reden
            })
                .finally(function () { self.zaalBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Annuleren mislukt.'));
                        }
                        return;
                    }
                    self.annuleerSluit();
                    self.rekTerug();
                    self.zaalActief = null;
                    self.laadZaal();
                    if (window.showToast) window.showToast('success', zin(gettext('%(naam)s geannuleerd'), { naam: tafel.naam }));
                });
        },

        /* --- Regels corrigeren --- */

        rekLaadRegels: function () {
            var self = this;
            if (!this.zaalActief) return;
            this._postZaal('/api/tables/receipt/', { table_id: this.zaalActief.id })
                .then(function (res) {
                    if (!res.ok) return;
                    // De bon geeft naam en aantal; de regel-id's komen uit dezelfde bron.
                    self.rekRegels = (res.data.regels || []).map(function (r, i) {
                        return { naam: r.naam, aantal: r.aantal, bedrag: r.bedrag,
                                 line_id: r.line_id || null, index: i,
                                 // Keuzeblad (ADR-0025): lijsten en keuzes van de regel.
                                 keuzelijsten: r.keuzelijsten || [], keuzes: r.keuzes || [],
                                 keuze_tekst: r.keuze_tekst || '', bewerkbaar: r.bewerkbaar !== false,
                                 verzonden: !!r.verzonden };
                    });
                });
        },

        /** Aantal van een regel bijstellen; nul betekent van de tafel af. */
        rekAantalBij: function (regel, stap) {
            var nieuw = regel.aantal + stap;
            regel.aantal = Math.max(0, nieuw);
        },

        /** De correctie doorgeven: wat op nul staat gaat eraf. */
        rekBewaarRegels: function () {
            var self = this;
            if (this.rekBezig || !this.zaalActief) return;
            var blijft = [];
            for (var i = 0; i < this.rekRegels.length; i++) {
                var r = this.rekRegels[i];
                if (r.aantal > 0 && r.line_id) {
                    blijft.push({ line_id: r.line_id, quantity: r.aantal });
                }
            }
            if (!blijft.length) {
                if (window.showToast) {
                    window.showToast('error', gettext('Een tafel zonder regels: reken hem af of geef hem vrij.'));
                }
                return;
            }
            this.rekBezig = true;
            this._postZaal('/api/tables/edit-lines/', {
                table_id: this.zaalActief.id, lines: blijft
            }).finally(function () { self.rekBezig = false; })
              .then(function (res) { self._rekKlaar(res, gettext('Regels bijgewerkt')); });
        },

        /* --- Splitsen --- */

        rekSplits: function (method) {
            var self = this;
            if (this.rekBezig || !this.zaalActief) return;
            var bedrag = this._rekBedrag();
            if (bedrag === null) return;
            this.rekBezig = true;
            this._postZaal('/api/tables/split-pay/', {
                table_id: this.zaalActief.id, method: method, amount: bedrag
            }).finally(function () { self.rekBezig = false; })
              .then(function (res) {
                  if (!res.ok) {
                      if (window.showToast) {
                          window.showToast('error', self._errText(res.data) || gettext('Deelbetaling mislukt.'));
                      }
                      return;
                  }
                  if (res.data.klaar) {
                      if (self.bonToonVerkocht) self.bonToonVerkocht(res.data.order_id);
                      self.zaalActief = null;
                      self.rekTerug();
                      self.laadZaal();
                      if (window.showToast) window.showToast('success', gettext('Rekening voldaan'));
                      return;
                  }
                  self._deelBinnen(res.data.openstaand);
              });
        },

        /** Een deel is binnen: verse stand, en meteen door met wat er nog te betalen is. */
        _deelBinnen: function (openstaand) {
            var self = this;
            this.rekBedrag = '';
            return this.laadZaal().then(function () {
                self._rekVerversActief();
                self.rekStand = 'betalen';
                var rest = openstaand || (self.zaalActief && self.zaalActief.bedrag);
                if (!rest || !window.showToast) return;
                window.showToast('success', zin(gettext('Deel betaald, nog EUR %(bedrag)s'), {
                    bedrag: String(rest).replace('.', ',')
                }));
            });
        },

        /* --- Fooi --- */

        rekFooi: function () {
            var self = this;
            if (this.rekBezig || !this.zaalActief) return;
            var bedrag = this._rekBedrag();
            if (bedrag === null) return;
            this.rekBezig = true;
            this._postZaal('/api/tables/tip/', {
                table_id: this.zaalActief.id, amount: bedrag, idempotency_key: this._uuid()
            }).finally(function () { self.rekBezig = false; })
              .then(function (res) { self._rekKlaar(res, gettext('Fooi toegevoegd')); });
        },

        /* --- Bon --- */

        rekLaadBon: function (email) {
            var self = this;
            if (!this.zaalActief) return;
            this._postZaal('/api/tables/receipt/', {
                table_id: this.zaalActief.id, email: email || ''
            }).then(function (res) {
                if (!res.ok) {
                    if (window.showToast) {
                        window.showToast('error', self._errText(res.data) || gettext('Bon ophalen mislukt.'));
                    }
                    return;
                }
                self.rekBon = res.data;
                if (email && res.data.gemaild && window.showToast) {
                    window.showToast('success', gettext('Bon gemaild'));
                }
            });
        },

        rekMailBon: function () {
            if (!this.rekEmail) return;
            this.rekLaadBon(this.rekEmail);
        },

        /* --- Verhuizen --- */

        /** De tafels waar dit gezelschap naartoe kan: alles wat vrij is. */
        /* --- Verhuizen en samenvoegen op de kaart (zaal v4) ---------------
         *
         * Aanwijzen, niet slepen: op een iPad met een natte vinger is slepen
         * onbetrouwbaar en de inzet is een hele rekening.
         */

        /** Zet de kaart in verhuis-stand voor de tafel die nu open staat. */
        startVerhuizen: function () {
            if (!this.zaalActief) return;
            this.zaalVerhuis = { van: this.zaalActief, doel: null };
            this.rekTerug();
            // Op de Kassa-tab staat geen kaart: spring naar de Zaal-tab.
            if (!this.zaalOpen) {
                window.dispatchEvent(new CustomEvent('kassa:ga-naar-zaal'));
            }
        },

        annuleerVerhuizen: function () {
            this.zaalVerhuis = null;
        },

        /**
         * Tik op een tafel in verhuis-stand.
         *
         * Vrij: meteen verhuizen, want daar kan niets misgaan. Bezet: eerst de
         * bevestigingsstrook, want samenvoegen is niet terug te draaien. De
         * herkomst zelf doet niets.
         */
        kiesVerhuisDoel: function (t) {
            if (!this.zaalVerhuis || this.rekBezig) return;
            if (t.id === this.zaalVerhuis.van.id) return;
            if (!t.bezet) {
                var self = this;
                this.zaalActief = this.zaalVerhuis.van;
                this.rekVerhuis(t);
                this.zaalVerhuis = null;
                return;
            }
            this.zaalVerhuis.doel = t;
        },

        /** Het onomkeerbare deel; de server bewaakt de echte grenzen. */
        bevestigSamenvoegen: function () {
            var self = this;
            var stand = this.zaalVerhuis;
            if (!stand || !stand.doel || this.rekBezig) return;
            var van = stand.van;
            var naar = stand.doel;
            this.rekBezig = true;
            this._postZaal('/api/tables/merge/', { van_id: van.id, naar_id: naar.id })
                .finally(function () { self.rekBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Samenvoegen mislukt.'));
                        }
                        // Nooit op een lokale aanname verder: haal de verse stand.
                        self.laadZaal();
                        return;
                    }
                    self.zaalVerhuis = null;
                    // Niet eerst op null: openTafel zet de verse doeltafel neer.
                    self.openTafel(naar);
                    if (window.showToast) {
                        window.showToast('success', zin(gettext('%(van)s samengevoegd met %(naar)s'), {
                            van: van.naam,
                            naar: naar.naam
                        }));
                    }
                });
        },

        /** Wat de bevestigingsstrook zegt: twee bedragen worden er een. */
        samenvoegTekst: function () {
            var stand = this.zaalVerhuis;
            if (!stand || !stand.doel) return '';
            var som = parseFloat(stand.van.bedrag || '0') + parseFloat(stand.doel.bedrag || '0');
            return zin(
                gettext('%(van)s (%(vanbedrag)s) samenvoegen met %(doel)s (%(doelbedrag)s): een rekening van %(som)s op %(doel)s.'),
                {
                    van: stand.van.naam,
                    vanbedrag: this.zaalBedrag(stand.van.bedrag),
                    doel: stand.doel.naam,
                    doelbedrag: this.zaalBedrag(stand.doel.bedrag),
                    som: this.zaalBedrag(som.toFixed(2))
                }
            );
        },

        /** De stand van een tafel op de kaart tijdens het verhuizen. */
        verhuisClass: function (t) {
            var stand = this.zaalVerhuis;
            if (!stand) return '';
            if (t.id === stand.van.id) return 'is-vertrekt';
            if (stand.doel && t.id === stand.doel.id) return 'is-gekozen';
            return t.bezet ? 'is-samenvoeg' : 'is-doel';
        },

        /** Het woord onder de tafel in verhuis-stand. */
        verhuisLabel: function (t) {
            var stand = this.zaalVerhuis;
            if (!stand) return '';
            if (t.id === stand.van.id) return pgettext('verhuis-stand', 'vertrekt');
            return t.bezet ? pgettext('verhuis-stand', 'samenvoegen') : pgettext('verhuis-stand', 'hierheen');
        },

        rekVrijeTafels: function () {
            var hier = this.zaalActief ? this.zaalActief.id : null;
            return this.zaalTafels.filter(function (t) {
                return !t.bezet && t.id !== hier;
            });
        },

        rekVerhuis: function (naar) {
            var self = this;
            if (this.rekBezig || !this.zaalActief) return;
            this.rekBezig = true;
            this._postZaal('/api/tables/move/', {
                van_id: this.zaalActief.id, naar_id: naar.id
            }).finally(function () { self.rekBezig = false; })
              .then(function (res) {
                  if (!res.ok) {
                      if (window.showToast) {
                          window.showToast('error', self._errText(res.data) || gettext('Verhuizen mislukt.'));
                      }
                      return;
                  }
                  self.zaalActief = null;
                  self.rekTerug();
                  self.laadZaal();
                  if (window.showToast) window.showToast('success', zin(gettext('Verhuisd naar %(naam)s'), { naam: naar.naam }));
              });
        },

        /* --- Hulpjes --- */

        /** Het ingevoerde bedrag als tekst, of null met een melding. */
        _rekBedrag: function () {
            var ruw = String(this.rekBedrag || '').replace(',', '.').trim();
            var getal = parseFloat(ruw);
            if (!ruw || isNaN(getal) || getal <= 0) {
                if (window.showToast) window.showToast('error', gettext('Vul een bedrag in.'));
                return null;
            }
            return getal.toFixed(2);
        },

        /** Na een geslaagde wijziging: zaal verversen en de sheet bijwerken. */
        _rekKlaar: function (res, melding) {
            var self = this;
            if (!res.ok) {
                if (window.showToast) {
                    window.showToast('error', this._errText(res.data) || gettext('Niet gelukt.'));
                }
                return;
            }
            this.rekTerug();
            this.laadZaal().then(function () { self._rekVerversActief(); });
            if (window.showToast) window.showToast('success', melding);
        },

        /** De open sheet laten meelopen met de verse cijfers uit de zaal. */
        _rekVerversActief: function () {
            if (!this.zaalActief) return;
            var vers = this._verseTafel(this.zaalActief.id);
            this.zaalActief = vers && vers.bezet ? vers : null;
        }
    };
};
