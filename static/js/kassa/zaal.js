/*
 * Kassa "zaal": de plattegrond bedienen en verbouwen.
 *
 * Twee standen op hetzelfde vlak. In BEDIENEN stuur je het mandje naar een
 * tafel, bestel je bij en reken je af (echte bestellingen, /api/tables/...).
 * In BEWERKEN teken je de zaal: bouwen (muur, deur, raam) en inrichten
 * (toonbank, vitrine, plant, tafels), via /api/floor/ en /api/tables/plan/.
 *
 * De rekenkant (meetlint, vastklikken, vormen) staat in zaal_bouw.js. Bouwt
 * verder op de gedeelde mandje-kern (window.kassaCartMixin) en wordt in
 * window.kassaVerkoop gemerged, net als de tafels-mixin.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaZaalMixin = function () {
    // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };
    var zin = function (fmt, waarden) {
        return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
    };

    return {
        zaalOpen: false,
        zaalEdit: false,
        zaalStand: 'inrichten',   // 'bouwen' of 'inrichten' binnen bewerken
        zaalTool: null,           // gekozen gereedschap, null = selecteren
        zaalTafels: [],
        zaalBalie: [],            // gesplitste toonbankverkopen: wel open, niet op de kaart
        zaalRuimte: null,          // gekozen ruimte-knop; null = de eerste (zaal_ruimtes.js)
        zaalElementen: [],
        zaalBreedte: 1000,        // zaalmaat in vloer-eenheden
        zaalDiepte: 900,
        zaalVorm: 'rechthoek',    // rechthoekige of ronde zaal
        zaalLaden: false,
        zaalFout: '',
        zaalOpslaan: false,
        zaalActief: null,         // bezette tafel in de afreken-sheet
        zaalSelectie: null,       // geselecteerde tafel in bewerkmodus
        zaalSleep: null,
        zaalRek: null,            // {tafel, start, w, h} tijdens het uitrekken
        zaalSleepEl: null,        // onderdeel dat nu verschoven wordt
        zaalBezig: false,         // er loopt een boeking; tweede tik negeren
        zaalVraag: null,          // {tafel} bevestiging voordat het mandje erop gaat
        zaalVraagReden: '',       // waarom er opnieuw gevraagd wordt (botsing)
        zaalPin: null,            // {order_id, bedrag, tafel} terwijl de terminal loeit
        zaalPinOnbevestigd: null, // tafel-id waarvan de laatste pin niet bevestigd is
        zaalPinPoll: null,
        zaalMuur: null,           // {x1,y1,x2,y2} tijdens het trekken
        zaalGhost: null,          // {x,y} waar het gekozen gereedschap zou landen
        zaalWijzigingen: false,
        // Een nieuwe tafel krijgt de ruimte van de laatst ingevulde (snel een terras vullen).
        _laatsteRuimte: '',

        /* --- Openen en laden --- */

        toggleZaal: function () {
            this.zaalOpen = !this.zaalOpen;
            if (this.zaalOpen) { this.openZaal(); } else { this._stopVerversen(); }
        },

        openZaal: function () {
            this.zaalEdit = false;
            this.zaalTool = null;
            // zaalActief blijft staan: wissel je van de Kassa-tab naar de Zaal-tab
            // met een tafel open, dan staat die tafel daar nog steeds open.
            this.zaalSelectie = null;
            this.zaalVraag = null;
            this.laadZaal();
            this._startVerversen();
        },

        /* De halve-minuut-verversing leeft sinds zaal v4 in tafel_paneel.js: de
           kolom "Open tafels" staat altijd in beeld, dus die timer draait ook
           als de plattegrond dicht is. Eén payload, één timer; twee zouden hier
           dubbel pollen. Deze twee blijven staan omdat openZaal/toggleZaal ze
           aanroepen en de bedoeling ("nu verversen", "laat maar lopen") leesbaar
           moet blijven. */
        _startVerversen: function () {
            if (this.startTafelKolom) { this.startTafelKolom(); }
        },

        _stopVerversen: function () {
            // Bewust niets: de kolom ververst door als de zaal dichtgaat.
        },

        /** Haal tafels en bouwlaag op (twee losse bronnen, één beeld). */
        laadZaal: function () {
            var self = this;
            this.zaalLaden = true;
            this.zaalFout = '';
            return Promise.all([
                fetch('/api/tables/', { headers: { Accept: 'application/json' } }),
                fetch('/api/floor/', { headers: { Accept: 'application/json' } })
            ]).then(function (responses) {
                if (!responses[0].ok || !responses[1].ok) throw new Error('laden mislukt');
                return Promise.all([responses[0].json(), responses[1].json()]);
            }).then(function (data) {
                self.zaalTafels = data[0].tafels || [];
                self.zaalBalie = data[0].balie || [];
                self.zaalElementen = data[1].elementen || [];
                self.zaalBreedte = data[1].breedte || 1000;
                self.zaalDiepte = data[1].diepte || 900;
                self.zaalVorm = data[1].vorm || 'rechthoek';
                window.kassaZaalBouw.zetVloer(self.zaalBreedte, self.zaalDiepte);
                self.zaalWijzigingen = false;
            }).catch(function () {
                self.zaalFout = gettext('De zaal kon niet geladen worden.');
            }).finally(function () {
                self.zaalLaden = false;
            });
        },

        /* --- Opslaan --- */

        /** Bewaar tafels en bouwlaag; geeft een belofte terug. */
        bewaarZaal: function () {
            var self = this;
            if (this.zaalOpslaan) return Promise.resolve();
            this.zaalOpslaan = true;
            return this._postZaal('/api/tables/plan/', { tafels: this._tafelPayload() })
                .then(function (res) {
                    if (!res.ok) throw res;
                    self.zaalTafels = res.data.tafels || [];
                    return self._postZaal('/api/floor/save/', { elementen: self._elementPayload() });
                })
                .then(function (res) {
                    if (!res.ok) throw res;
                    self.zaalElementen = res.data.elementen || [];
                    self.zaalWijzigingen = false;
                    if (window.showToast) window.showToast('success', gettext('Zaal opgeslagen'));
                })
                .catch(function (res) {
                    if (window.showToast) {
                        window.showToast('error', self._errText(res && res.data) || gettext('Opslaan mislukt.'));
                    }
                })
                .finally(function () { self.zaalOpslaan = false; });
        },

        _tafelPayload: function () {
            var uit = [];
            for (var i = 0; i < this.zaalTafels.length; i++) {
                var t = this.zaalTafels[i];
                var rij = {
                    naam: t.naam, pos_x: Math.round(t.pos_x), pos_y: Math.round(t.pos_y),
                    shape: t.shape, seats: t.seats,
                    size_x: Math.round(t.size_x || window.kassaZaalBouw.TAFEL_MAAT),
                    size_y: Math.round(t.size_y || window.kassaZaalBouw.TAFEL_MAAT),
                    color: t.color || '',
                    ruimte: (t.ruimte || '').trim()
                };
                if (t.id) rij.id = t.id;
                uit.push(rij);
            }
            return uit;
        },

        _elementPayload: function () {
            var uit = [];
            for (var i = 0; i < this.zaalElementen.length; i++) {
                var e = this.zaalElementen[i];
                var rij = {
                    kind: e.kind,
                    x1: Math.round(e.x1), y1: Math.round(e.y1),
                    x2: Math.round(e.x2), y2: Math.round(e.y2),
                    label: e.label || '', color: e.color || '', flip: !!e.flip
                };
                if (e.id) rij.id = e.id;
                uit.push(rij);
            }
            return uit;
        },

        /* --- Bedienen --- */

        /** Bevestigde boeking: mandje op de tafel zetten. */
        bevestigTafel: function () {
            var vraag = this.zaalVraag;
            this.zaalVraag = null;
            this.zaalVraagReden = '';
            if (vraag) this.stuurNaarTafel(vraag.tafel);
        },

        /** Wat er te bevestigen valt: hoeveel regels naar welke tafel. */
        vraagTekst: function () {
            if (!this.zaalVraag) return '';
            var t = this.zaalVraag.tafel;
            return this.zaalVraagReden || zin(
                t.bezet
                    ? gettext('%(aantal)s regel(s) naar %(naam)s (bijbestellen)')
                    : gettext('%(aantal)s regel(s) naar %(naam)s'),
                { aantal: this.orderLines.length, naam: t.naam }
            );
        },

        stuurNaarTafel: function (tafel) {
            var self = this;
            if (this.zaalBezig) return;
            this.zaalBezig = true;
            var url = tafel.bezet ? '/api/tables/add/' : '/api/tables/open/';
            // Eén sleutel per poging: komt dezelfde boeking twee keer aan (dubbele
            // tik, netwerk-retry), dan telt de server hem maar een keer.
            if (!this._boekSleutel) this._boekSleutel = this._uuid();
            this._postZaal(url, {
                table_id: tafel.id,
                lines: this.cartLinesPayload(),
                idempotency_key: this._boekSleutel
            }).finally(function () { self.zaalBezig = false; }).then(function (res) {
                if (!res.ok) {
                    // Botsing met een andere kassa: die opende de tafel net. De
                    // bedoeling blijft "dit mandje hoort bij die tafel", dus vraag
                    // meteen of het bijbesteld mag worden in plaats van te falen.
                    self.laadZaal().then(function () {
                        var vers = self._verseTafel(tafel.id);
                        if (vers && vers.bezet && !tafel.bezet) {
                            self._boekSleutel = null;
                            self.zaalVraagReden = zin(
                                gettext('%(naam)s is inmiddels bezet. Toch bijbestellen?'),
                                { naam: vers.naam }
                            );
                            self.zaalVraag = { tafel: vers };
                            return;
                        }
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Niet gelukt.'));
                        }
                    });
                    return;
                }
                self._boekSleutel = null;
                self.clearCart();
                self.laadZaal();
                if (window.showToast) {
                    window.showToast('success', zin(gettext('Op %(naam)s gezet'), { naam: tafel.naam }));
                }
            });
        },

        /** De tafel zoals hij nu bij de server bekend is. */
        _verseTafel: function (id) {
            var alle = this.zaalTafels.concat(this.zaalBalie);
            for (var i = 0; i < alle.length; i++) {
                if (alle[i].id === id) return alle[i];
            }
            return null;
        },

        /** Afreken-sheet openen met een verse stand, niet met een oud bedrag. */
        opentAfrekenen: function (tafel) {
            var self = this;
            this.laadZaal().then(function () {
                var vers = self._verseTafel(tafel.id);
                if (!vers || !vers.bezet) {
                    if (window.showToast) {
                        window.showToast('error', zin(gettext('%(naam)s is inmiddels vrij.'), { naam: tafel.naam }));
                    }
                    return;
                }
                // Verse sheet: nooit blijven hangen in het splits- of fooi-scherm
                // van de vorige tafel.
                if (self.rekTerug) self.rekTerug();
                self.zaalActief = vers;
                // Het tafelpaneel toont de regels meteen (geen apart
                // "Regels"-scherm meer), dus die moeten hier al binnen zijn.
                if (self.rekLaadRegels) self.rekLaadRegels();
            });
        },

        /** Een tafel vrijgeven waarvan de bestelling niet meer open staat. */
        geefTafelVrij: function () {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || this.zaalBezig) return;
            this.zaalBezig = true;
            this._postZaal('/api/tables/release/', { table_id: tafel.id })
                .finally(function () { self.zaalBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Vrijgeven mislukt.'));
                        }
                        return;
                    }
                    self.zaalActief = null;
                    self.laadZaal();
                    if (window.showToast) window.showToast('success', zin(gettext('%(naam)s vrijgegeven'), { naam: tafel.naam }));
                });
        },

        /** Heeft deze bakkerij een pinterminal? Dan loopt pin daarover. */
        heeftTerminal: function () {
            return (this.pinTerminals || []).length > 0;
        },

        /** Start de pinterminal voor wat er openstaat, of voor een deel (bedrag). */
        startTafelPin: function (bedrag) {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || this.zaalBezig) return;
            this.zaalBezig = true;
            var body = { table_id: tafel.id, idempotency_key: this._uuid() };
            if (bedrag) body.amount = bedrag;
            this._postZaal('/api/tables/pin/start/', body).finally(function () { self.zaalBezig = false; }).then(function (res) {
                if (!res.ok) {
                    if (window.showToast) {
                        window.showToast('error', self._errText(res.data) || gettext('Pin starten mislukt.'));
                    }
                    return;
                }
                self.zaalPinOnbevestigd = null; // een nieuwe poging is leidend
                self.resetPinMelding();
                self.zaalPin = {
                    order_id: res.data.order_id,
                    bedrag: res.data.bedrag,
                    tafel: tafel
                };
                self._pollTafelPin();
            });
        },

        /** Wachten tot de terminal klaar is; de webhook rondt de tafel af. */
        _pollTafelPin: function () {
            var self = this;
            this._stopTafelPin();
            this.zaalPinPoll = window.setInterval(function () {
                if (!self.zaalPin) { self._stopTafelPin(); return; }
                fetch('/api/pin/status/?order_id=' + encodeURIComponent(self.zaalPin.order_id), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' },
                    credentials: 'same-origin'
                }).then(function (r) { return r.ok ? r.json() : null; })
                  .then(function (data) {
                      if (!data) return;
                      self.verwerkPinFeedback(data);
                      if (data.state === 'paid') {
                          var naam = self.zaalPin.tafel.naam;
                          if (self.bonToonVerkocht) self.bonToonVerkocht(self.zaalPin.order_id);
                          self._stopTafelPin();
                          self.zaalPin = null;
                          self.zaalActief = null;
                          self.laadZaal();
                          if (window.showToast) {
                              window.showToast('success', zin(gettext('%(naam)s afgerekend (pinterminal)'), { naam: naam }));
                          }
                      } else if (data.state === 'part_paid') {
                          self._stopTafelPin();
                          self.zaalPin = null;
                          self._deelBinnen();
                      } else if (data.state === 'failed') {
                          self._stopTafelPin();
                          self.zaalPin = null;
                          if (window.showToast) {
                              window.showToast('error', gettext('Pinbetaling mislukt of afgebroken.'));
                          }
                      } else if (data.state === 'unconfirmed') {
                          // De aanbieder weet de uitkomst niet: de rekening blijft open en
                          // de poging staat aan de serverkant al opzij.
                          self.zaalPinOnbevestigd = self.zaalPin.tafel.id;
                          self._stopTafelPin();
                          self.zaalPin = null;
                          self.laadZaal().then(function () { self._rekVerversActief(); });
                      }
                  }).catch(function () { /* volgende tik probeert opnieuw */ });
            }, 2000);
        },

        _stopTafelPin: function () {
            if (this.zaalPinPoll) {
                window.clearInterval(this.zaalPinPoll);
                this.zaalPinPoll = null;
            }
        },

        /** De terminal stoppen en de tafel laten staan zoals hij was. */
        /**
         * Kassier breekt de pin aan tafel af: de poging gaat opzij, de REKENING
         * blijft staan.
         *
         * Eigen endpoint, niet /api/pin/cancel/: dat annuleert de hele order, en
         * aan een tafel is die order de rekening. Dan zou alles wat het
         * gezelschap gegeten heeft uit de omzet vallen en bleef er een tafel over
         * die niet meer af te rekenen is, precies op het moment dat de terminal
         * hapert. Afhalen werkt om dezelfde reden om dat endpoint heen.
         */
        afbrekenTafelPin: function () {
            var self = this;
            var tafel = this.zaalActief;
            if (!this.zaalPin || !tafel) return;
            this._stopTafelPin();
            this.zaalPin = null;
            return this._postZaal('/api/tables/pin/cancel/', { table_id: tafel.id })
                .then(function (res) {
                    if (!res.ok && window.showToast) {
                        window.showToast('error', self._errText(res.data) || gettext('Afbreken mislukt.'));
                    }
                    return self.laadZaal().then(function () { self._rekVerversActief(); });
                });
        },

        rekenTafelAf: function (method) {
            var self = this;
            var tafel = this.zaalActief;
            if (!tafel || this.zaalBezig) return;
            this.zaalBezig = true;
            this._postZaal('/api/tables/settle/', { table_id: tafel.id, method: method })
                .finally(function () { self.zaalBezig = false; })
                .then(function (res) {
                    if (!res.ok) {
                        if (window.showToast) {
                            window.showToast('error', self._errText(res.data) || gettext('Afrekenen mislukt.'));
                        }
                        return;
                    }
                    if (self.bonToonVerkocht) self.bonToonVerkocht(tafel.order_id);
                    self.zaalActief = null;
                    self.laadZaal();
                    if (window.showToast) {
                        var gedaan = method === 'contant'
                            ? zin(gettext('%(naam)s afgerekend (contant)'), { naam: tafel.naam })
                            : method === 'pin'
                                ? zin(gettext('%(naam)s afgerekend (pin)'), { naam: tafel.naam })
                                : tafel.naam + ' afgerekend (' + method + ')';
                        window.showToast('success', gedaan);
                    }
                });
        },

        /* --- Tekenhulp voor het scherm --- */

        zaalMidden: function (el) { return window.kassaZaalBouw.midden(el); },
        zaalMaat: function (el) { return window.kassaZaalBouw.lengteTekst(el); },

        /** De bouwlaag als svg-tekst (Alpine kan geen x-for binnen een svg). */
        zaalSvg: function () {
            return window.kassaZaalTekening.bouwlaag(this.zaalElementen) +
                window.kassaZaalTekening.voorbeeldMuur(this.zaalMuur);
        },

        /** Tik op de bouwlaag: zoek via data-idx welk onderdeel geraakt is. */
        tikBouwlaag: function (event) {
            if (!this.zaalEdit || this.zaalTool) return;
            var knoop = event.target;
            while (knoop && !knoop.getAttribute) knoop = knoop.parentNode;
            var idx = null;
            while (knoop && idx === null) {
                var attr = knoop.getAttribute ? knoop.getAttribute('data-idx') : null;
                if (attr !== null && attr !== undefined) idx = parseInt(attr, 10);
                knoop = knoop.parentNode;
            }
            if (idx === null || isNaN(idx)) return;
            var element = this.zaalElementen[idx];
            if (element) this.tikElement(element, event);
        },

        /** De ruimte-knoppen boven de zaal; leeg in een zaak zonder ruimtes. */
        zaalRuimteLijst: function () {
            return window.kassaZaalRuimtes ? window.kassaZaalRuimtes(this.zaalTafels) : [];
        },

        /** De gekozen ruimte, of de eerste als er (nog) niets gekozen is. */
        actieveRuimte: function () {
            var lijst = this.zaalRuimteLijst();
            if (!lijst.length) return null;
            var gekozen = this.zaalRuimte;
            return lijst.some(function (r) { return r.naam === gekozen; }) ? gekozen : lijst[0].naam;
        },

        /** Welke tafels op de vloer staan: bij bewerken alles, anders die van de ruimte. */
        zichtbareTafels: function () {
            if (this.zaalEdit || !window.kassaZaalFilter) return this.zaalTafels;
            return window.kassaZaalFilter(this.zaalTafels, this.actieveRuimte());
        },

        /** Is er op deze tafel al een deel betaald? Dan telt het openstaande bedrag. */
        deelBetaald: function (tafel) {
            return !!tafel && parseFloat(tafel.al_betaald || '0') > 0;
        },

        zaalBedrag: function (waarde) {
            return '\u20ac ' + String(waarde || '0.00').replace('.', ',');
        },

        /** Rond of hoekig, voor het voorbeeld en de landingsplek. */
        ghostVorm: function () {
            return window.kassaZaalBouw.voorbeeldMaat(this.zaalTool, null).rond
                ? 'is-rond' : 'is-vierkant';
        },

        /** Het voorbeeld onder de vinger, in de vorm en maat van wat er komt. */
        ghostStijl: function () {
            var B = window.kassaZaalBouw;
            if (!this.zaalGhost) return 'display:none';
            return B.maatStijl(this.zaalGhost, B.voorbeeldMaat(this.zaalTool, null));
        },

        /** De landingsplek van de tafel die je versleept: zijn eigen maat. */
        landingStijl: function () {
            var B = window.kassaZaalBouw;
            if (!this.zaalSleep || !this.zaalSleep.landing) return 'display:none';
            return B.maatStijl(this.zaalSleep.landing, B.tafelMaat(this.zaalSleep.tafel));
        },

        /** Het voorbeeld van een deur of raam, liggend op de gevonden muur. */
        muurGhostStijl: function () {
            var B = window.kassaZaalBouw;
            var vak = this.muurGhost();
            if (!vak) return 'display:none';
            var horizontaal = Math.abs(vak.x2 - vak.x1) >= Math.abs(vak.y2 - vak.y1);
            var lengte = horizontaal ? Math.abs(vak.x2 - vak.x1) : Math.abs(vak.y2 - vak.y1);
            var maat = horizontaal
                ? { w: lengte, h: B.MUUR_DIKTE + 6 }
                : { w: B.MUUR_DIKTE + 6, h: lengte };
            return B.maatStijl({ x: (vak.x1 + vak.x2) / 2, y: (vak.y1 + vak.y2) / 2 }, maat);
        },

        /** Deur en raam liggen op een muur: het vak daar, of niets. */
        muurGhost: function () {
            var B = window.kassaZaalBouw;
            if (!this.zaalGhost || (this.zaalTool !== 'deur' && this.zaalTool !== 'raam')) {
                return null;
            }
            var breedte = this.zaalTool === 'deur' ? B.DEUR_BREEDTE : B.RAAM_BREEDTE;
            return B.opDichtsteMuur(this.zaalGhost, this.zaalElementen, breedte);
        },

        /** Waar het eigenschappen-kaartje hangt: onder de tafel of onder het onderdeel. */
        kaartStijl: function () {
            var sel = this.zaalSelectie;
            if (!sel) return '';
            var B = window.kassaZaalBouw;
            var punt = this.selectieIsTafel()
                ? { x: sel.pos_x, y: sel.pos_y }
                : B.midden(sel);
            // Zak onder de tafel door, inclusief zijn eigen hoogte en de greep,
            // anders ligt het kaartje op een grote tafel over de greep heen.
            var half = this.selectieIsTafel() ? B.tafelMaat(sel).h / 2 : 0;
            var onder = this.selectieIsTafel() ? 26 : 24;
            return 'left:' + (punt.x / B.vloer().w * 100) + '%; top: calc(' +
                ((punt.y + half) / B.vloer().h * 100) + '% + ' + onder + 'px)';
        },

        /**
         * Het kaartje valt over het scherm, niet binnen de vloer (die knipt af; de productowner 29 nov).
         * Eerst op zijn plek onder de tafel meten, dan vast op het scherm zetten: opzij schuiven
         * aan de randen, boven de tafel als er onder geen plek is.
         */
        kaartBinnen: function (el) {
            var sel = this.zaalSelectie;
            var vloer = el && el.parentElement;
            if (!sel || !vloer) return;
            var B = window.kassaZaalBouw;
            el.setAttribute('style', this.kaartStijl());
            var r = el.getBoundingClientRect();
            var m = 8;
            var W = window.innerWidth;
            var H = window.innerHeight;
            var h = Math.min(r.height, H - 2 * m);
            var onder = this.selectieIsTafel() ? 26 : 24;
            var hoog = this.selectieIsTafel()
                ? B.tafelMaat(sel).h / B.vloer().h * vloer.getBoundingClientRect().height : 0;
            var top = r.top;
            var links = r.left;
            if (top + h > H - m) {
                var boven = r.top - onder - hoog - onder - h;
                if (boven >= m) {
                    top = boven;
                } else {
                    // Past niet onder en niet boven: naast de tafel, rechts of anders links.
                    var midden = r.left + r.width / 2;
                    var breed = this.selectieIsTafel()
                        ? B.tafelMaat(sel).w / B.vloer().w * vloer.getBoundingClientRect().width : 0;
                    var rechts = midden + breed / 2 + 16;
                    links = rechts + r.width <= W - m ? rechts : midden - breed / 2 - 16 - r.width;
                    top = Math.min(Math.max(m, r.top - onder - hoog), H - h - m);
                }
            }
            links = Math.min(Math.max(m, links), Math.max(m, W - r.width - m));
            el.style.position = 'fixed';
            el.style.transform = 'none';
            el.style.left = links + 'px';
            el.style.top = top + 'px';
            el.style.maxHeight = (H - 2 * m) + 'px';
            el.style.overflowY = r.height > H - 2 * m ? 'auto' : '';
        },

        /** Plek en maat van een tafel op de vloer (html bovenop de bouwlaag). */
        tafelStijl: function (tafel) {
            var B = window.kassaZaalBouw;
            return B.maatStijl({ x: tafel.pos_x, y: tafel.pos_y }, B.tafelMaat(tafel));
        },

        /** De maat van een tafel in centimeters, zoals het kaartje hem toont. */
        maatTekst: function (tafel) {
            var B = window.kassaZaalBouw;
            var maat = B.tafelMaat(tafel);
            return zin(gettext('%(breedte)s bij %(diepte)s cm'), {
                breedte: B.naarCm(maat.w),
                diepte: B.naarCm(maat.h)
            });
        },

        /** Begin het uitrekken van de geselecteerde tafel aan zijn hoek. */
        startRekken: function (tafel, event) {
            var B = window.kassaZaalBouw;
            var maat = B.tafelMaat(tafel);
            this.zaalRek = { tafel: tafel, start: B.puntUitEvent(event, this.$refs.zaalVlak),
                             w: maat.w, h: maat.h };
            var doel = event && event.currentTarget;
            if (doel && doel.setPointerCapture && event.pointerId !== undefined) {
                doel.setPointerCapture(event.pointerId);
            }
            event.stopPropagation();
        },

        /** Rek de tafel mee met de vinger: breedte en diepte los van elkaar. */
        rek: function (event) {
            if (!this.zaalRek) return;
            var B = window.kassaZaalBouw;
            var nu = B.puntUitEvent(event, this.$refs.zaalVlak);
            var tafel = this.zaalRek.tafel;
            // Vanuit het midden: de hoek trekken maakt de tafel aan beide kanten groter.
            tafel.size_x = B.maatBinnen(this.zaalRek.w + (nu.x - this.zaalRek.start.x) * 2);
            tafel.size_y = B.maatBinnen(this.zaalRek.h + (nu.y - this.zaalRek.start.y) * 2);
            this.zaalWijzigingen = true;
            event.stopPropagation();
        },

        /** Loslaten: de maat klikt vast op een halve stap, zodat het netjes blijft. */
        stopRekken: function () {
            if (!this.zaalRek) return;
            var B = window.kassaZaalBouw;
            var tafel = this.zaalRek.tafel;
            tafel.size_x = B.maatVastklikken(tafel.size_x);
            tafel.size_y = B.maatVastklikken(tafel.size_y);
            this.zaalRek = null;
        },

        /* --- Hulpjes --- */

        _postZaal: function (url, body) {
            return fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRFToken': this._csrf() },
                body: JSON.stringify(body)
            }).then(function (resp) {
                return resp.json().then(function (data) {
                    return { ok: resp.ok, data: data };
                }).catch(function () {
                    return { ok: resp.ok, data: {} };
                });
            }).catch(function () {
                if (window.showToast) window.showToast('error', gettext('Netwerkfout, probeer opnieuw.'));
                return { ok: false, data: {} };
            });
        },

        /** Idempotentie-sleutel; crypto.randomUUID bestaat niet op iOS 14. */
        _uuid: function () {
            if (window.crypto && window.crypto.randomUUID) return window.crypto.randomUUID();
            return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
                var r = (Math.random() * 16) | 0;
                var v = c === 'x' ? r : ((r & 0x3) | 0x8);
                return v.toString(16);
            });
        }
    };
};
