/*
 * Kassa "zaal": de bewerk-kant van de plattegrond.
 *
 * Alles wat je doet terwijl je de zaal tekent: gereedschap kiezen, muren
 * trekken, onderdelen plaatsen, selecteren, verslepen, draaien, kleuren en de
 * zaalmaat instellen. Het bedienen (mandje naar een tafel, afrekenen) staat in
 * zaal.js; de rekenkant in zaal_bouw.js.
 *
 * Wordt net als de andere mixins in window.kassaVerkoop gemerged, dus `this` is
 * hetzelfde object: de staat (zaalTafels, zaalElementen, ...) woont in zaal.js.
 *
 * Safari 14-safe (kassa-iPad): var, function-expressies, geen ?./spread/destructuring.
 */
window.kassaZaalBewerkMixin = function () {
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
        /* --- Gereedschap --- */

        kiesTool: function (tool) {
            this.zaalTool = this.zaalTool === tool ? null : tool;
            this.zaalSelectie = null;
        },

        wisselStand: function (stand) {
            this.zaalStand = stand;
            this.zaalTool = null;
            this.zaalSelectie = null;
        },

        startBewerken: function () {
            this.zaalEdit = true;
            this.zaalStand = 'inrichten';
            this.zaalActief = null;
        },

        /** Klaar met bewerken: alles bewaren en terug naar bedienen. */
        klaarMetBewerken: function () {
            var self = this;
            this.bewaarZaal().then(function () {
                self.zaalEdit = false;
                self.zaalTool = null;
                self.zaalSelectie = null;
            });
        },

        /* --- Tekenen op de vloer --- */

        /** Vinger op de vloer: begint een muur, plaatst iets, of doet niets. */
        vloerNeer: function (event) {
            if (!this.zaalEdit || !this.zaalTool) return;
            var B = window.kassaZaalBouw;
            var vlak = this.$refs.zaalVlak;
            if (!vlak) return;

            if (this.zaalTool === 'muur') {
                var p = B.gesnaptPunt(event, vlak);
                this.zaalMuur = { kind: 'muur', x1: p.x, y1: p.y, x2: p.x, y2: p.y };
                return;
            }
            var punt = B.gesnaptPunt(event, vlak);
            if (this.zaalTool === 'deur' || this.zaalTool === 'raam') {
                punt = B.puntUitEvent(event, vlak);
                this._plaatsInMuur(punt, this.zaalTool);
                return;
            }
            if (this.zaalTool === 'tafel-rond' || this.zaalTool === 'tafel-vierkant') {
                this._plaatsTafel(punt, this.zaalTool === 'tafel-rond' ? 'rond' : 'vierkant');
                return;
            }
            this._plaatsBlok(punt, this.zaalTool);
        },

        /** Vinger beweegt: trek de muur mee of sleep de tafel. */
        vloerBeweeg: function (event) {
            var B = window.kassaZaalBouw;
            var vlak = this.$refs.zaalVlak;
            if (!vlak) return;
            if (this.zaalMuur) {
                var p = B.gesnaptPunt(event, vlak);
                var recht = B.rechtHouden({ x: this.zaalMuur.x1, y: this.zaalMuur.y1 }, p);
                this.zaalMuur.x2 = recht.x;
                this.zaalMuur.y2 = recht.y;
                return;
            }
            if (this.zaalSleep) {
                // De tafel volgt de vinger vloeiend; het vak eronder laat zien waar
                // hij vastklikt zodra je loslaat.
                var los = B.puntUitEvent(event, vlak);
                this.zaalSleep.tafel.pos_x = los.x;
                this.zaalSleep.tafel.pos_y = los.y;
                this.zaalSleep.landing = B.gesnaptPunt(event, vlak);
                this.zaalWijzigingen = true;
                return;
            }
            // Zonder sleep: laat zien waar het gekozen gereedschap zou landen.
            if (this.zaalEdit && this.zaalTool && this.zaalTool !== 'muur') {
                this.zaalGhost = B.gesnaptPunt(event, vlak);
            }
        },

        /** Vinger van de vloer af: geen voorbeeld meer tonen. */
        vloerUit: function () {
            this.zaalGhost = null;
        },

        /** Vinger los: muur vastleggen of het slepen beëindigen. */
        vloerLos: function () {
            if (this.zaalMuur) {
                var muur = this.zaalMuur;
                this.zaalMuur = null;
                if (muur.x1 === muur.x2 && muur.y1 === muur.y2) return;
                this.zaalElementen.push({
                    id: null, kind: 'muur',
                    x1: muur.x1, y1: muur.y1, x2: muur.x2, y2: muur.y2, label: ''
                });
                this.zaalWijzigingen = true;
            }
            if (this.zaalSleep && this.zaalSleep.landing) {
                // Loslaten: de tafel valt in het vak dat je zag.
                this.zaalSleep.tafel.pos_x = this.zaalSleep.landing.x;
                this.zaalSleep.tafel.pos_y = this.zaalSleep.landing.y;
            }
            this.zaalSleep = null;
        },

        _plaatsInMuur: function (punt, kind) {
            var B = window.kassaZaalBouw;
            var breedte = kind === 'deur' ? B.DEUR_BREEDTE : B.RAAM_BREEDTE;
            var vak = B.opDichtsteMuur(punt, this.zaalElementen, breedte);
            if (!vak) {
                if (window.showToast) {
                    window.showToast('error', kind === 'deur'
                        ? gettext('Zet een deur op een muur.')
                        : gettext('Zet een raam op een muur.'));
                }
                return;
            }
            this.zaalElementen.push({
                id: null, kind: kind, color: '', flip: false,
                x1: vak.x1, y1: vak.y1, x2: vak.x2, y2: vak.y2, label: ''
            });
            this.zaalWijzigingen = true;
        },

        _plaatsBlok: function (punt, kind) {
            var B = window.kassaZaalBouw;
            var maat = B.blokMaat(kind);
            this.zaalElementen.push({
                id: null,
                kind: kind,
                x1: B.binnen(punt.x - maat.w / 2, B.vloer().w),
                y1: B.binnen(punt.y - maat.h / 2, B.vloer().h),
                x2: B.binnen(punt.x + maat.w / 2, B.vloer().w),
                y2: B.binnen(punt.y + maat.h / 2, B.vloer().h),
                label: kind === 'zonelabel' ? pgettext('standaardnaam', 'Zone') : '',
                color: '', flip: false
            });
            this.zaalWijzigingen = true;
        },

        _plaatsTafel: function (punt, vorm) {
            var n = this.zaalTafels.length + 1;
            var tafelNaam = function (nummer) {
                return zin(pgettext('standaardnaam', 'Tafel %(nummer)s'), { nummer: nummer });
            };
            var naam = tafelNaam(n);
            while (this._naamBestaat(naam)) { n = n + 1; naam = tafelNaam(n); }
            this.zaalTafels.push({
                id: null, naam: naam, pos_x: punt.x, pos_y: punt.y,
                shape: vorm, seats: vorm === 'rond' ? 2 : 4,
                size_x: window.kassaZaalBouw.TAFEL_MAAT,
                size_y: window.kassaZaalBouw.TAFEL_MAAT, color: '',
                ruimte: this._laatsteRuimte || '',
                bezet: false, bedrag: '0.00', regels: 0, stil_minuten: 0
            });
            this.zaalWijzigingen = true;
        },

        _naamBestaat: function (naam) {
            var lower = naam.toLowerCase();
            for (var i = 0; i < this.zaalTafels.length; i++) {
                if ((this.zaalTafels[i].naam || '').toLowerCase() === lower) return true;
            }
            return false;
        },

        /* --- Selecteren en wijzigen --- */

        /** Tik op een tafel: bedienen of selecteren, afhankelijk van de stand. */
        tikTafel: function (tafel, event) {
            if (this.zaalEdit) {
                if (this.zaalTool) return;
                this.zaalSelectie = tafel;
                this.zaalSleep = { tafel: tafel };
                // Vangen op de tafel zelf (niet op het label eronder), zodat elke
                // beweging bij deze tafel blijft aankomen, ook buiten de vloer.
                var doel = event && event.currentTarget;
                if (doel && doel.setPointerCapture && event.pointerId !== undefined) {
                    doel.setPointerCapture(event.pointerId);
                }
                return;
            }
            if (!tafel.id) {
                if (window.showToast) window.showToast('error', gettext('Sla de zaal eerst op.'));
                return;
            }
            if (this.zaalBezig) return;
            // Staat de kaart in verhuis-stand, dan wijst deze tik het doel aan.
            if (this.zaalVerhuis) { this.kiesVerhuisDoel(tafel); return; }
            // Sinds zaal v4: een bezette tafel open je in het paneel rechts, een
            // vrije tafel zegt alleen hoe je er iets op zet. Het mandje op een
            // tafel zetten loopt via de knop "Tafel opslaan", niet via de kaart:
            // een tik op de kaart mag nooit ongemerkt geld verplaatsen.
            if (tafel.bezet) { this.openTafel(tafel); return; }
            this.zaalHint = zin(
                gettext('%(naam)s is vrij. Zet er iets op met "Tafel opslaan" op de Kassa-tab.'),
                { naam: tafel.naam }
            );
        },

        /** Tik op een bouwelement: selecteren en meteen kunnen verslepen. */
        tikElement: function (element, event) {
            if (!this.zaalEdit || this.zaalTool) return;
            this.zaalSelectie = element;
            var B = window.kassaZaalBouw;
            this.zaalSleepEl = {
                element: element,
                start: B.puntUitEvent(event, this.$refs.zaalVlak),
                x1: element.x1, y1: element.y1, x2: element.x2, y2: element.y2
            };
        },

        /** Verschuif het geselecteerde onderdeel mee met de vinger. */
        sleepElement: function (event) {
            if (!this.zaalSleepEl) return;
            var B = window.kassaZaalBouw;
            var nu = B.puntUitEvent(event, this.$refs.zaalVlak);
            var dx = nu.x - this.zaalSleepEl.start.x;
            var dy = nu.y - this.zaalSleepEl.start.y;
            var el = this.zaalSleepEl.element;
            el.x1 = B.binnen(this.zaalSleepEl.x1 + dx, B.vloer().w);
            el.y1 = B.binnen(this.zaalSleepEl.y1 + dy, B.vloer().h);
            el.x2 = B.binnen(this.zaalSleepEl.x2 + dx, B.vloer().w);
            el.y2 = B.binnen(this.zaalSleepEl.y2 + dy, B.vloer().h);
            this.zaalWijzigingen = true;
        },

        /** Loslaten: het onderdeel klikt met zijn beginpunt vast op het raster. */
        losElement: function () {
            if (!this.zaalSleepEl) return;
            var B = window.kassaZaalBouw;
            var el = this.zaalSleepEl.element;
            var vast = B.snapPunt({ x: el.x1, y: el.y1 });
            var dx = vast.x - el.x1;
            var dy = vast.y - el.y1;
            el.x1 = B.binnen(el.x1 + dx, B.vloer().w);
            el.y1 = B.binnen(el.y1 + dy, B.vloer().h);
            el.x2 = B.binnen(el.x2 + dx, B.vloer().w);
            el.y2 = B.binnen(el.y2 + dy, B.vloer().h);
            this.zaalSleepEl = null;
        },

        /** Draai het geselecteerde onderdeel een kwartslag, of spiegel een deur. */
        draaiSelectie: function () {
            var sel = this.zaalSelectie;
            if (!sel || this.selectieIsTafel()) return;
            if (sel.kind === 'deur' || sel.kind === 'raam') {
                sel.flip = !sel.flip;
            } else {
                // Blok een kwartslag: breedte en hoogte wisselen rond het midden.
                var B = window.kassaZaalBouw;
                var m = B.midden(sel);
                var halfB = Math.abs(sel.x2 - sel.x1) / 2;
                var halfH = Math.abs(sel.y2 - sel.y1) / 2;
                sel.x1 = B.binnen(m.x - halfH, B.vloer().w);
                sel.x2 = B.binnen(m.x + halfH, B.vloer().w);
                sel.y1 = B.binnen(m.y - halfB, B.vloer().h);
                sel.y2 = B.binnen(m.y + halfB, B.vloer().h);
            }
            this.zaalWijzigingen = true;
        },

        /** Geef het geselecteerde onderdeel of de tafel een kleur uit het palet. */
        zetKleur: function (kleur) {
            if (!this.zaalSelectie) return;
            this.zaalSelectie.color = kleur;
            this.zaalWijzigingen = true;
        },

        /* --- Zaalmaat --- */

        /** De zaal groter of kleiner maken, per halve meter. */
        zaalMaatBij: function (dx, dy) {
            var B = window.kassaZaalBouw;
            var stap = 62;
            this.zaalBreedte = Math.max(B.VLOER_MIN, Math.min(B.VLOER_MAX, this.zaalBreedte + dx * stap));
            this.zaalDiepte = Math.max(B.VLOER_MIN, Math.min(B.VLOER_MAX, this.zaalDiepte + dy * stap));
            this._zaalMaatToepassen();
        },

        /** Even diep als breed: een vierkante (of bij een ronde zaal: cirkel-) vloer. */
        zaalVierkant: function () {
            this.zaalDiepte = this.zaalBreedte;
            this._zaalMaatToepassen();
        },

        /** Wissel tussen een rechthoekige en een ronde zaal. */
        zaalVormWissel: function () {
            this.zaalVorm = this.zaalVorm === 'rond' ? 'rechthoek' : 'rond';
            this._zaalMaatToepassen();
        },

        _zaalMaatToepassen: function () {
            var self = this;
            window.kassaZaalBouw.zetVloer(this.zaalBreedte, this.zaalDiepte);
            this._postZaal('/api/floor/size/', {
                breedte: this.zaalBreedte, diepte: this.zaalDiepte, vorm: this.zaalVorm
            }).then(function (res) {
                if (!res.ok && window.showToast) {
                    window.showToast('error', self._errText(res.data) || gettext('Zaalmaat opslaan mislukt.'));
                }
            });
        },

        /** Een zaalmaat in meters, zoals het scherm hem toont. */
        zaalMeters: function (eenheden) {
            var B = window.kassaZaalBouw;
            return (B.naarCm(eenheden) / 100).toFixed(2).replace('.', ',') + ' m';
        },

        /** Verhouding en rasterstap van de vloer, allebei uit de zaalmaat.
         *  Staat er een sheet open (bevestigen of afrekenen), dan maakt de vloer
         *  daar ruimte voor; anders schuiven ze over elkaar heen. */
        vloerStijl: function () {
            var cel = 62;
            // Vaste ruimte voor balk en voet. Sinds zaal v4 GEEN extra reservering
            // meer voor een open tafel: de rekening staat rechts naast de kaart in
            // plaats van in een sheet eronder, dus de kaart verandert nooit meer
            // van maat als je een tafel aantikt.
            var ruimte = 132;
            return 'aspect-ratio:' + this.zaalBreedte + ' / ' + this.zaalDiepte +
                '; width: min(100%, calc((95vh - ' + ruimte + 'px) * ' +
                this.zaalBreedte + ' / ' + this.zaalDiepte + '))' +
                '; background-size:' + (cel / this.zaalBreedte * 100) + '% ' +
                (cel / this.zaalDiepte * 100) + '%';
        },

        /** De viewBox van de bouwlaag volgt de zaalmaat. */
        viewBox: function () {
            return '0 0 ' + this.zaalBreedte + ' ' + this.zaalDiepte;
        },

        /** Het vlakje van een kleurknop; leeg toont de standaard-ondergrond. */
        kleurStijl: function (kleur) {
            return kleur ? 'background:' + kleur : '';
        },

        /** Het kleurpalet, gelijk aan wat de server accepteert. */
        kleuren: function () {
            return window.kassaZaalTekening.PALET;
        },

        selectieIsTafel: function () {
            return !!(this.zaalSelectie && this.zaalSelectie.naam !== undefined);
        },

        stoelenBij: function (aantal) {
            if (!this.selectieIsTafel()) return;
            var nieuw = (this.zaalSelectie.seats || 0) + aantal;
            this.zaalSelectie.seats = Math.max(1, Math.min(20, nieuw));
            this.zaalWijzigingen = true;
        },

        zetVorm: function (vorm) {
            if (!this.selectieIsTafel()) return;
            this.zaalSelectie.shape = vorm;
            this.zaalWijzigingen = true;
        },

        /** Haal het geselecteerde ding van de plattegrond. */
        verwijderSelectie: function () {
            var sel = this.zaalSelectie;
            if (!sel) return;
            if (this.selectieIsTafel()) {
                if (sel.bezet) {
                    if (window.showToast) {
                        window.showToast('error', zin(gettext('%(naam)s heeft een lopende bestelling.'), { naam: sel.naam }));
                    }
                    return;
                }
                this.zaalTafels = this.zaalTafels.filter(function (t) { return t !== sel; });
            } else {
                this.zaalElementen = this.zaalElementen.filter(function (e) { return e !== sel; });
            }
            this.zaalSelectie = null;
            this.zaalWijzigingen = true;
        }
    };
};
