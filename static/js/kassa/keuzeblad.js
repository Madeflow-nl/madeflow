/**
 * Keuzeblad van de kassa (PLAN_KEUZELIJSTEN COMMIT_26, ADR-0025; ontwerp: de Ventoso-demo).
 *
 * Factory `window.kassaKeuzeblad()` voor een Alpine-component. Een product met keuzelijsten
 * (uit de productlijst: `product.keuzelijsten`) opent het blad; de medewerker tikt keuzes aan en
 * het blad levert `{ keuzes: [{keuze_id, aantal}], namen, meerprijsIncl }` via `opClaar`.
 *
 * Gedrag zoals de demo:
 * - een verplichte lijst met één keuze is vanzelf gekozen (coupe: "1 persoon");
 * - min = max = 1: één tik kiest en gaat door naar de volgende lijst;
 * - herhaling: elke tik telt op (Pistache 2x) tot het maximum; anders aan/uit;
 * - maximum bereikt: verdere tikken doen niets;
 * - zijn alle lijsten vol, dan sluit het blad vanzelf en gaat de regel erop;
 * - op een balietoestel vallen lijsten met "niet aan de balie" weg;
 * - is alles verplichte al gekozen bij het openen, dan gaat het product meteen op de bon (één tik);
 *   optionele lijsten open je later met een tik op de regel (`start(product, klaar, keuzes)`).
 * De server toetst alles opnieuw bij afrekenen (`valideer_keuzes`); dit is alleen gemak.
 *
 * Zoals de demo (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_11/13):
 * - een lijst met getallen (Personen) is een eigen eerste stap: "voor hoeveel personen?";
 *   is daarna alles verplichte gekozen (balie: smaken vallen weg), dan meteen op de bon;
 * - zodra alles verplichte gekozen is, staat het product op de bon (geen sprong naar Extra's);
 * - tik op een volle lijst zegt hoe je wisselt (tik een bol bovenaan); geen stille tik;
 * - × of tik ernaast bewaart wat er staat als het compleet is; Annuleer gooit het weg.
 */
(function () {
    'use strict';

    var gettext = window.django && typeof django.gettext === 'function'
        ? django.gettext
        : function (s) { return s; };

    function isGetalLijst(lijst) {
        return (lijst.keuzes || []).length > 0 && lijst.keuzes.every(function (k) {
            return k.getal !== null && k.getal !== undefined && k.getal !== '';
        });
    }

    function zin(tekst, waarden) {
        return tekst.replace(/%\((\w+)\)s/g, function (_m, k) { return waarden[k]; });
    }

    window.kassaKeuzeblad = function (opties) {
        opties = opties || {};
        return {
            open: false,
            product: null,
            lijsten: [],
            gekozen: {},      // lijst_id -> { keuze_id: aantal }
            actief: 0,        // index van de lijst die nu open staat
            stap: 'keuzes',   // 'personen' (eerste stap) of 'keuzes'
            melding: '',      // korte uitleg bij een tik op een volle lijst
            balie: !!opties.balie,
            _klaar: null,

            /** Open het blad; geeft false terug als er niets te kiezen valt (direct op de bon).
             *  altijdOpen: toch openen (lang indrukken, "Extra's of zonder"; handheld C13b). */
            start: function (product, klaar, bewerk, altijdOpen) {
                var self = this;
                var lijsten = (product.keuzelijsten || []).filter(function (l) {
                    return !(self.balie && l.niet_aan_balie) && l.keuzes && l.keuzes.length;
                });
                // Eerst de stap wisselen (C10c): Alpine werkt de wijzigingen af in de volgorde
                // waarin ze vallen. Zo ruimt het de keuzestap op vóór het de tegels van de nieuwe
                // lijsten bouwt; anders bouwde het bij een product met personen-stap (IJsportie) eerst
                // ~40 tegels die meteen weer weg moesten.
                this.stap = '';
                this.product = product;
                this.lijsten = lijsten;
                this.gekozen = {};
                this.actief = 0;
                this._klaar = klaar;
                lijsten.forEach(function (l) {
                    self.gekozen[l.lijst_id] = {};
                    if (l.min >= 1 && l.keuzes.length === 1) {
                        self.gekozen[l.lijst_id][l.keuzes[0].id] = l.min;
                    }
                });
                // Alles verplichte is al gekozen (coupe, gewone koffie): meteen op de bon, zoals
                // de demo; optionele lijsten (extra's, zonder) open je later via de regel.
                if (bewerk) this._zetGekozen(bewerk);
                if (!bewerk && !altijdOpen && this.compleet() && !this._personenOpen()) {
                    this._lever();
                    return false;
                }
                this.melding = '';
                this.stap = !bewerk && this._personenOpen() ? 'personen' : 'keuzes';
                this.actief = this._eersteOpen();
                this.open = true;
                return true;
            },

            /** De lijst met getallen (Personen), of null. */
            personenLijst: function () {
                for (var i = 0; i < this.lijsten.length; i++) {
                    if (isGetalLijst(this.lijsten[i])) return this.lijsten[i];
                }
                return null;
            },

            /** Is een getal-lijst nog niet gekozen (en is er echt iets te kiezen)? */
            _personenOpen: function () {
                var lijst = this.personenLijst();
                return !!lijst && lijst.keuzes.length > 1 && this.totaal(lijst) === 0;
            },

            /** De open lijst als lijst van één (of leeg): alleen die bouwt het blad (C10c). */
            actieveLijst: function () {
                var l = this.lijsten[this.actief];
                return l && this.isTab(l) ? [l] : [];
            },

            /** Een tab per lijst, behalve de getal-lijst: die is de eerste stap. */
            isTab: function (lijst) { return !isGetalLijst(lijst); },

            kiesPersonen: function (keuze) {
                var lijst = this.personenLijst();
                if (!lijst) return;
                this.gekozen[lijst.lijst_id] = {};
                this.gekozen[lijst.lijst_id][keuze.id] = 1;
                this.gekozen = Object.assign({}, this.gekozen);
                if (!this.bewerkt && this.compleet()) { this._lever(); return; }
                this.stap = 'keuzes';
                this.actief = this._eersteOpen();
            },

            /** "2 pers." uit de gekozen getal-keuze, leeg zonder. */
            personenTekst: function () {
                var lijst = this.personenLijst();
                if (!lijst) return '';
                var g = this.gekozen[lijst.lijst_id] || {};
                var keuze = lijst.keuzes.filter(function (k) { return g[k.id]; })[0];
                return keuze ? zin(gettext('%(aantal)s pers.'), { aantal: keuze.getal }) : '';
            },

            /** "nog 1" voor de eerste verplichte lijst die nog niet vol is (voettekst). */
            nogVoet: function () {
                for (var i = 0; i < this.lijsten.length; i++) {
                    var l = this.lijsten[i];
                    var nog = l.min - this.totaal(l);
                    if (nog > 0 && this.isTab(l)) return zin(gettext('nog %(aantal)s'), { aantal: nog });
                }
                return '';
            },

            /** Bestaande regel bewerken: de keuzes van die regel staan al aan. */
            _zetGekozen: function (keuzes) {
                var self = this;
                (keuzes || []).forEach(function (k) {
                    self.lijsten.forEach(function (l) {
                        if (l.keuzes.some(function (x) { return x.id === k.keuze_id; })) {
                            self.gekozen[l.lijst_id][k.keuze_id] = k.aantal;
                        }
                    });
                });
            },

            totaal: function (lijst) {
                var g = this.gekozen[lijst.lijst_id] || {};
                return Object.keys(g).reduce(function (s, k) { return s + g[k]; }, 0);
            },

            aantal: function (lijst, keuze) {
                return (this.gekozen[lijst.lijst_id] || {})[keuze.id] || 0;
            },

            /** "nog 2" zolang het minimum niet gehaald is; leeg daarna. */
            nogTekst: function (lijst) {
                var nog = lijst.min - this.totaal(lijst);
                return nog > 0 ? zin(gettext('nog %(aantal)s'), { aantal: nog }) : '';
            },

            vol: function (lijst) { return this.totaal(lijst) >= lijst.max; },
            compleet: function () {
                var self = this;
                return this.lijsten.every(function (l) { return self.totaal(l) >= l.min; });
            },

            tik: function (lijst, keuze) {
                var g = this.gekozen[lijst.lijst_id];
                var huidig = g[keuze.id] || 0;
                if (lijst.max === 1 && lijst.min === 1) {
                    this.gekozen[lijst.lijst_id] = {};
                    this.gekozen[lijst.lijst_id][keuze.id] = 1;
                    this._verder();
                    return;
                }
                if (!lijst.herhaling && huidig) {
                    delete g[keuze.id];
                    this.gekozen[lijst.lijst_id] = Object.assign({}, g);
                    return;
                }
                if (this.vol(lijst)) {
                    this.melding = lijst.herhaling && lijst.min === lijst.max
                        ? gettext('Alles is gekozen. Tik bovenaan op een keuze om te wisselen.')
                        : gettext('Het maximum is bereikt.');
                    return;
                }
                this.melding = '';
                g[keuze.id] = huidig + 1;
                this.gekozen[lijst.lijst_id] = Object.assign({}, g);
                if (this.vol(lijst)) this._verder();
            },

            /** Haal één tel weg (de slot-weergave bij bollen). */
            min1: function (lijst, keuze) {
                var g = this.gekozen[lijst.lijst_id];
                if (!g[keuze.id]) return;
                g[keuze.id] -= 1;
                if (!g[keuze.id]) delete g[keuze.id];
                this.gekozen[lijst.lijst_id] = Object.assign({}, g);
                this.melding = '';
            },

            toevoegen: function () {
                if (!this.compleet()) return;
                this._lever();
            },

            /** Annuleer: weggooien, zonder iets op de bon te zetten. */
            sluiten: function () {
                this.open = false;
                this.product = null;
            },

            /** × of tik ernaast: bewaren wat er staat als het compleet is, anders weggooien. */
            bewaarEnSluit: function () {
                if (this.open && this.stap === 'keuzes' && this.compleet()) { this._lever(); return; }
                this.sluiten();
            },

            /** Alles verplichte gekozen: op de bon (bij een nieuw product), anders de volgende lijst. */
            _verder: function () {
                if (this._allesVol() || (!this.bewerkt && this.compleet())) { this._lever(); return; }
                var volgende = this._eersteOpen();
                if (volgende !== -1) this.actief = volgende;
            },

            _eersteOpen: function () {
                var eerste = -1;
                for (var i = 0; i < this.lijsten.length; i++) {
                    if (!this.isTab(this.lijsten[i])) continue;
                    if (eerste === -1) eerste = i;
                    if (!this.vol(this.lijsten[i])) return i;
                }
                return eerste === -1 ? 0 : eerste;
            },

            _allesVol: function () {
                var self = this;
                return this.lijsten.every(function (l) { return self.vol(l); });
            },

            /** Keuzes, namen ("Pistache 2x") en de meerprijs incl. btw, in lijstvolgorde. */
            resultaat: function () {
                var self = this;
                var keuzes = [];
                var namen = [];
                var meerprijs = 0;
                this.lijsten.forEach(function (l) {
                    l.keuzes.forEach(function (k) {
                        var n = self.aantal(l, k);
                        if (!n) return;
                        keuzes.push({ keuze_id: k.id, aantal: n });
                        namen.push(n > 1 ? k.naam + ' ' + n + 'x' : k.naam);
                        meerprijs += (parseFloat(k.meerprijs_incl) || 0) * n;
                    });
                });
                return { keuzes: keuzes, namen: namen, meerprijsIncl: Math.round(meerprijs * 100) / 100 };
            },

            _lever: function () {
                var product = this.product;
                var uit = this.resultaat();
                this.open = false;
                if (this._klaar) this._klaar(product, uit);
            }
        };
    };

    /**
     * Het blad op het kassascherm (COMMIT_27): koppelt de picker (nieuw product) en het mandje
     * (regel bewerken) aan het keuzeblad via twee haken op window.
     */
    window.kassaKeuzebladScherm = function (opties) {
        var blad = window.kassaKeuzeblad(opties);
        blad.bewerkt = false;
        blad.init = function () {
            var self = this;
            /** Picker: true als het blad het product afhandelt (geopend of direct op de bon). */
            window.keuzebladStart = function (product, picker, altijdOpen) {
                if (!product.keuzelijsten || !product.keuzelijsten.length) return false;
                if ((product.variants && product.variants.length) || product.allows_custom_text) {
                    return false;
                }
                self.bewerkt = false;
                return nieuw(product, picker, altijdOpen);
            };
            /** Lang indrukken (handheld C13b): het blad open, ook als niets verplicht is. */
            window.keuzebladStartOpen = function (product, picker) {
                return window.keuzebladStart(product, picker, true);
            };
            function nieuw(product, picker, altijdOpen) {
                self.start(product, function (p, uit) {
                    picker._dispatchAdd({
                        productId: p.id,
                        qty: 1,
                        variantId: null,
                        optionIds: [],
                        keuzes: uit.keuzes,
                        keuzeNamen: uit.namen,
                        meerprijsIncl: uit.meerprijsIncl
                    });
                }, null, altijdOpen);
                return true;
            }
            /** Mandje: tik op een regel met keuzelijsten opent het blad met die keuzes. */
            window.keuzebladBewerk = function (regel, opgeslagen) {
                if (!regel.keuzelijsten || !regel.keuzelijsten.length) return;
                self.bewerkt = true;
                self.start({ name: regel.productName, keuzelijsten: regel.keuzelijsten }, function (_p, uit) {
                    var basis = (regel.unitPrice || 0) - (regel.meerprijsIncl || 0);
                    regel.keuzes = uit.keuzes;
                    regel.optionNames = uit.namen;
                    regel.meerprijsIncl = uit.meerprijsIncl;
                    regel.unitPrice = Math.round((basis + uit.meerprijsIncl) * 100) / 100;
                    if (opgeslagen) opgeslagen(regel);
                }, regel.keuzes || []);
            };
            /** Tafelpaneel (T6): tik op een tafelregel opent het blad met de keuzes van die regel. */
            window.keuzebladTafel = function (regel, klaar) {
                self.bewerkt = true;
                self.start({ name: regel.naam, keuzelijsten: regel.keuzelijsten }, function (_p, uit) {
                    klaar(uit);
                }, regel.keuzes || []);
            };
        };
        return blad;
    };
})();
