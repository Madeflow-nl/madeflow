/**
 * Rekenblad voor het recept-detail 1-scherm (ADR-0027), voor elke bakkerij.
 *
 * Na laden, opslaan of herladen toont het scherm de grammen die de server uitrekent uit de
 * opgeslagen vorm: dezelfde bouwer en dezelfde rekenmotor als productie. Het scherm rekent die
 * getallen niet zelf. Zo kan "het scherm toont iets anders dan productie afweegt" bij een
 * ongewijzigd recept niet voorkomen, welke vorm het recept ook heeft.
 *
 * Wijzigt de bakker iets, dan houdt het scherm het getypte getal vast (getypt.js) en vraagt het
 * voorbeeld van de server met de lijst getypte wijzigingen: de echte opslag in een transactie die
 * wordt teruggedraaid. Wat er tijdens het wijzigen staat, is zo wat opslaan bewaart.
 *
 * Een nieuw recept gaat net zo: het voorbeeld zonder recept-id draait de echte aanmaak (regel
 * "leeg vel") en gaat terug. Een open proef of oudere versie: de lijst op de stand van die versie
 * (`versie`). Een eigen opslag-payload bouwt het scherm niet meer (plan oude invoer weg, O8).
 *
 * Bij "Toon het recept voor Nx" (weergave.js) vraagt het scherm het rekenblad en het voorbeeld met
 * `keer=N`; wat de tabel dan toont komt uit `weergave` van het antwoord (`_toonOp`, per regel).
 *
 * Er is geen tweede rekenweg in het scherm meer (COMMIT_15): `recipes/tests/test_scherm_rekent_niet.py`
 * houdt dat zo.
 *
 * Safari 14+ compatible.
 */

import { apiGet, apiPost } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { DEBOUNCE_MS } from '../shared/constants.js';
import { gettext } from '../shared/taal.js';
import { alleenProductie } from './getypt-nieuw.js';

/**
 * `regel_id` -> de plekken in de boom waar die regel is uitgerekend; daarnaast per recept
 * erboven en ingrediënt (`ouder|ingredient_id`) dezelfde plekken, voor de terugval.
 */
function indexeer(blad) {
    var index = {};
    var opIngredient = {};
    var regels = (blad && blad.regels) || {};
    // N keer het recept (weergave.js): per sleutel de grammen in dezelfde volgorde als `regels`.
    var toon = (blad && blad.weergave && blad.weergave.regels) || {};
    Object.keys(regels).forEach(function (sleutel) {
        var ouder = parseInt(sleutel.split('/')[0], 10) || 0;
        regels[sleutel].forEach(function (r, i) {
            // Het getoonde percentage (R9a): `procent` van de server, ook in een gramdeeg.
            var pct = r.procent !== undefined ? r.procent : r.percentage;
            var plek = { ouder: ouder, gram: r.gram, percentage: pct, gebruikt: false, toon: (toon[sleutel] || [])[i] };
            if (r.regel_id != null) (index[r.regel_id] = index[r.regel_id] || []).push(plek);
            if (r.ingredient_id != null) {
                var k = ouder + '|' + r.ingredient_id;
                (opIngredient[k] = opIngredient[k] || []).push(plek);
            }
        });
    });
    return { opRegel: index, opIngredient: opIngredient };
}

/** De eerste vrije plek van hetzelfde ingrediënt onder hetzelfde recept, of null. */
function terugval(index, ouder, ing) {
    if (ing.ingredient_id == null) return null;
    var plekken = index.opIngredient[ouder + '|' + ing.ingredient_id] || [];
    for (var i = 0; i < plekken.length; i++) {
        if (!plekken[i].gebruikt) return plekken[i];
    }
    return null;
}

/** De plek die bij deze kaart hoort: eerst op het recept erboven, anders de eerste vrije. */
function kies(plekken, ouderId) {
    var i;
    for (i = 0; i < plekken.length; i++) {
        if (!plekken[i].gebruikt && ouderId != null && plekken[i].ouder === ouderId) return plekken[i];
    }
    for (i = 0; i < plekken.length; i++) {
        if (!plekken[i].gebruikt) return plekken[i];
    }
    return plekken[0] || null;
}

/** Wijkt het getal op het scherm af van dat van de server (meer dan de afronding)? */
function verschilt(scherm, server) {
    var a = parseFloat(scherm);
    if (isNaN(a)) return true;
    return Math.abs(a - server) > 0.005;
}

/**
 * Gewicht en procent van een koppelregel uit het rekenblad (R9a): op `<ouder>/<kind>`, anders het
 * enige koppel naar dat kind in de boom (een geërfde koppeling van een basisdeeg). Null als de
 * server het koppel niet kent: dan blijft de regel zoals hij was, het scherm telt niets op.
 */
function koppelVan(blad, ouder, kindId) {
    var koppels = (blad && blad.koppel_regels) || {};
    var toon = (blad && blad.weergave && blad.weergave.koppel_regels) || {};
    var sleutel = ouder + '/' + kindId;
    if (!koppels[sleutel]) {
        var passend = Object.keys(koppels).filter(function (k) { return k.split('/')[1] === String(kindId); });
        if (passend.length !== 1) return null;
        sleutel = passend[0];
    }
    // Met het gewicht van de tak bij N keer het recept (weergave.js).
    return Object.assign({ toon: toon[sleutel] }, koppels[sleutel]);
}

/** Zet het getal van *plek* op de regel (zie pasRekenbladToe voor *behoud* en *toon*). */
function zet(ing, plek, behoud, toon) {
    plek.gebruikt = true;
    if (toon && plek.toon != null) toon[ing.uid] = plek.toon;
    // Tijdens het wijzigen (behoud): een getal dat gelijk is aan wat er staat blijft als
    // tekst staan, anders verliest de bakker een half getypt "12." in het veld.
    if (!behoud || verschilt(ing.amount_grams, plek.gram)) ing.amount_grams = plek.gram;
    // Het opgeslagen percentage van precies deze regel (twee keer water: elk het zijne).
    if (plek.percentage != null && (!behoud || verschilt(ing.percentage, plek.percentage))) {
        ing.percentage = plek.percentage;
    }
}

/**
 * Zet de grammen van het rekenblad op de regels van de kaarten (pure functie op de kaarten).
 * Eerst op de sleutel van de regel. Een regel die zo geen plek vindt, krijgt daarna de eerste
 * vrije plek van hetzelfde ingrediënt onder hetzelfde recept: een nieuw getypte regel, of een
 * regel die alleen in een proef bestaat (die krijgt bij elk teruggedraaid terugzetten een
 * nieuwe sleutel). Wat dan nog geen plek heeft, blijft zoals het was. Een koppelregel krijgt
 * het gewicht en procent van zijn koppel in het rekenblad (`koppel_regels`, R9a).
 *
 * *koppelPct*: ook het procent van een koppel van de server overnemen (getypte wijzigingen, R9b2:
 * het scherm stuurt geen koppelpercentage, de server bewaart wat hij toont).
 *
 * *toon*: een leeg object dat per regel (uid) het gewicht bij N keer het recept krijgt, als het
 * rekenblad een `weergave` heeft (weergave.js).
 *
 * @returns {number} hoeveel regels een getal van de server kregen
 */
function pasRekenbladToe(cards, blad, receptId, behoud, koppelPct, toon) {
    var index = indexeer(blad);
    var opId = {};
    var gezet = 0;
    var zonderPlek = [];
    cards.forEach(function (card) { opId[card.id] = card; });
    cards.forEach(function (card) {
        // Het recept erboven: voor het hoofddeeg niets (0), voor een subrecept het recept
        // waar het in zit. Geërfde regels van een basisdeeg hangen onder het recept zelf.
        var ouder = card.ouder_recept_id != null ? card.ouder_recept_id : (card.linked_recipe_id ? receptId : 0);
        card.ingredients.forEach(function (ing) {
            if (ing.childRef) return;
            var waar = ing.inherited ? receptId : ouder;
            var plekken = ing.regel_id != null ? index.opRegel[ing.regel_id] : null;
            var plek = plekken ? kies(plekken, waar) : null;
            if (!plek) {
                zonderPlek.push([ing, waar]);
                return;
            }
            zet(ing, plek, behoud, toon);
            gezet++;
        });
    });
    // Pas na alle sleutels: zo neemt de terugval nooit de plek van een regel die hem op zijn
    // eigen sleutel had.
    zonderPlek.forEach(function (paar) {
        var plek = terugval(index, paar[1], paar[0]);
        if (!plek) return;
        zet(paar[0], plek, behoud, toon);
        gezet++;
    });
    cards.forEach(function (card) {
        // Het recept van deze kaart: het hoofddeeg is het recept zelf.
        var ouder = card.linked_recipe_id || receptId;
        card.ingredients.forEach(function (ing) {
            if (!ing.childRef) return;
            var kind = opId[ing.childRef.cardId];
            // Ook een leeg subrecept krijgt het gewicht van de server: het weegt wat zijn regels
            // wegen (besluit 2a, 10 dec 2026), dus 0 g zonder regels. Het scherm hield het getypte
            // gewicht (360 g, deeg 1790) terwijl de server 0 rekende (1670; hertest C, oranje).
            if (!kind) return;
            // Het gewicht van de hele tak, van de server (een koppel direct onder het recept is
            // binnen de afronding het getypte gewicht; bakkersregel 5, 6 dec 2026).
            var koppel = koppelVan(blad, ouder, ing.childRef.recipeId);
            if (!koppel) return;
            // Een deeg met procenten: het percentage van de koppeling is de waarheid (filmsessie
            // 9 dec 18b).
            ing._pctVast = blad.rekenwijze === 'pct' && String(ouder) === String(receptId);
            if (!behoud || verschilt(ing.amount_grams, koppel.gram)) ing.amount_grams = koppel.gram;
            if (toon && koppel.toon != null) toon[ing.uid] = koppel.toon;
            // Een opgeslagen koppelpercentage (detail-antwoord) blijft staan; zonder krijgt de
            // regel het procent van de server.
            var leegPct = ing.percentage == null || ing.percentage === '';
            if (koppel.procent != null && (leegPct || (koppelPct && verschilt(ing.percentage, koppel.procent)))) {
                ing.percentage = koppel.procent;
            }
        });
    });
    return gezet;
}

/** De query van het rekenblad met de weergave-keuze erbij (pure functie); *begin* is '' of '?versie=..'. */
function weergaveQuery(begin, vraag) {
    if (!vraag) return begin;
    return begin + (begin ? '&' : '?') + 'keer=' + encodeURIComponent(vraag.keer);
}

var rekenbladMixin = {
    /** @type {number|null} */
    _calcTimeout: null,

    /** Vraag de server om de uitkomst, na een korte pauze (één verzoek per afgeronde invoer). */
    triggerCalculate: function () {
        var self = this;
        if (self._calcTimeout) clearTimeout(self._calcTimeout);
        self._calcTimeout = setTimeout(function () {
            self.calculateResult();
        }, DEBOUNCE_MS);
    },

    /** Welke stand het scherm toont: 'live' of de id van de open versie (voor de racecheck). */
    _rekenbladStand: function () {
        return this.openVersie ? 'versie:' + this.openVersie.id : 'live';
    },

    /**
     * De rekenronde van het scherm: bij een ongewijzigd recept het rekenblad van de opgeslagen
     * vorm, tijdens het wijzigen het voorbeeld. Beide van de server.
     */
    calculateResult: async function () {
        if (this.isDirty || this.prodDirty) return this._voorbeeldRonde();
        // Een nieuw recept zonder wijziging: er is nog niets om te rekenen.
        if (!this.recipeId) {
            this.calculationResult = null;
            return undefined;
        }
        var voor = this.recipeId;
        var stand = this._rekenbladStand();
        var beurt = this._rekenbladBeurt = (this._rekenbladBeurt || 0) + 1;
        var blad = null;
        var vraag = this.weergaveVraag ? this.weergaveVraag() : null;
        var query = weergaveQuery(this.openVersie ? '?versie=' + encodeURIComponent(this.openVersie.id) : '', vraag);
        try {
            blad = await apiGet('/recipes/api/recipes/' + voor + '/rekenblad/' + query);
        } catch (err) {
            blad = null;
        }
        // Een nieuwer verzoek is onderweg: alleen het laatste antwoord telt.
        if (beurt !== this._rekenbladBeurt) return undefined;
        // Intussen gewijzigd, een andere versie of proef geopend of een ander recept geladen:
        // dan geldt dit antwoord niet meer.
        if (this.recipeId !== voor || this._rekenbladStand() !== stand ||
            this.isDirty || this.prodDirty) return undefined;
        // Geen antwoord (fout of niet door te rekenen): de kaarten houden de opgeslagen grammen
        // van het detail; geen eigen rekenweg die iets anders zou tonen dan productie.
        if (!blad) {
            toast('error', gettext('Berekening mislukt'));
            this.calculationResult = null;
            // Zonder rekenblad kan de server nu niet rekenen: typen meldt dat (getypt.js, O6).
            if (this._lijstNaRust) this._lijstNaRust(null);
            return undefined;
        }
        this._zetRekenblad(blad, false, vraag);
        // Of de server de getypte wijziging neemt, staat in het rekenblad in rust (getypt.js).
        if (this._lijstNaRust) this._lijstNaRust(blad);
        return undefined;
    },

    /**
     * Zet een rekenblad van de server op de kaarten en in de uitkomst. *vraag*: de weergave-keuze
     * waarmee het gevraagd is; koos de bakker intussen een ander aantal, dan vraagt het scherm
     * het opnieuw (klikproef 9 dec, hoog b).
     */
    _zetRekenblad: function (blad, behoud, vraag) {
        // Een nieuw recept heeft nog geen id: dan dat van de teruggedraaide aanmaak.
        var lijst = !!(behoud && this.lijstModus && this.lijstModus());
        var toon = {};
        pasRekenbladToe(this.cards, blad, this.recipeId || blad.recept_id, behoud, lijst, toon);
        // Wat de tabel bij N keer het recept toont (weergave.js); de knop volgt dit antwoord.
        this.rekenbladWeergave = blad.weergave || null;
        this._toonOp = toon;
        this.cards = this.cards.slice();
        this.rekenbladBatch = blad.batch;
        // Of het deeg in procenten of in gram rekent (typuitleg.js kiest er de tekst op).
        this.rekenbladRekenwijze = blad.rekenwijze || null;
        // De getallen van de kop (R9a): batch, aantal, stuk, afwegen en verlies van de server.
        this.rekenbladKop = blad.kop || null;
        // Alleen procenten en geen stuksgewicht: geen gewicht, het scherm zegt dat (regel 7).
        this.rekenbladHeeftGewicht = blad.heeft_gewicht !== false;
        // Een voordeeg zonder eigen gewicht: zijn gewicht in het brood (kop.js).
        if (!this.rekenbladHeeftGewicht && this._laadVoordeegInOuder && !this.voordeegInOuder) this._laadVoordeegInOuder();
        this.rekenbladProducten = blad.producten || [];
        // De kostprijs van dezelfde uitkomst: het zijpaneel loopt mee tijdens het wijzigen.
        this.rekenbladKost = blad.kostprijs === undefined ? undefined : blad.kostprijs;
        this.calculationResult = blad.uitkomst;
        var nu = this.weergaveVraag ? this.weergaveVraag() : null;
        if (JSON.stringify(nu) !== JSON.stringify(vraag || null)) this.calculateResult();
    },

    /** Wat er naar het voorbeeld gaat: de lijst getypte wijzigingen; null = niet te vragen. */
    _voorbeeldBody: function () {
        var lijst = this._lijstVerzoek();
        if (lijst && (this.openVersie || this.nieuweProefNaam)) {
            // Een open proef (R9c): de lijst op de stand van de proef, met de getypte producten;
            // een nieuwe proef die nog niet is opgeslagen rekent op live met die producten (R9d).
            if (this.openVersie) lijst.versie = this.openVersie.id;
            var getypt = this.maakProductenBody ? this.maakProductenBody() : [];
            if (getypt.length) lijst.producten = getypt;
        }
        // Met versies aan wordt opslaan zonder open versie een nieuwe proef: een gedeeld subrecept
        // mag dan, zoals in een open proef (koude blik 7f7b4953d, M5).
        if (lijst && this.versiesAan && !this.openVersie && this.recipeId && !this.verseVariant) lijst.nieuwe_proef = true;
        return lijst;
    },

    /**
     * Tijdens het wijzigen: het voorbeeld van de server, de echte opslag die wordt teruggedraaid.
     * Een antwoord geldt alleen als het het laatste is en er sindsdien niets meer is gewijzigd.
     */
    _voorbeeldRonde: async function () {
        var voor = this.recipeId;
        var stand0 = this._rekenbladStand();
        var beurt = this._rekenbladBeurt = (this._rekenbladBeurt || 0) + 1;
        var body = this._voorbeeldBody();
        if (!body) return undefined;
        // Een leeg nieuw recept met alleen een productiekeuze: niets te rekenen, geen melding.
        if (!voor && alleenProductie(body.wijzigingen)) {
            this._wachtKlaar();
            this._lijstFout = null;
            this.calculationResult = null;
            return undefined;
        }
        var stand = JSON.stringify(body);
        var vraag = voor && this.weergaveVraag ? this.weergaveVraag() : null;
        var antwoord = null;
        try {
            // Een nieuw recept: dezelfde lijst naar het voorbeeld van aanmaken (O4, "leeg vel").
            antwoord = voor
                ? await apiPost('/recipes/api/recipes/' + voor + '/rekenblad/voorbeeld/', vraag ? Object.assign({ weergave: vraag }, body) : body)
                : await apiPost('/recipes/api/recipes/rekenblad/voorbeeld/', body);
        } catch (err) {
            antwoord = null;
        }
        if (beurt !== this._rekenbladBeurt) return undefined;
        return this._lijstRonde(antwoord, voor, stand0, stand, vraag);
    },

    /**
     * Het antwoord op de lijst getypte wijzigingen: alleen als het nog geldt; een weigering of
     * geen antwoord meldt getypt.js, het getypte veld blijft staan.
     */
    _lijstRonde: function (antwoord, voor, stand0, stand, vraag) {
        if (this.recipeId !== voor || this._rekenbladStand() !== stand0 ||
            !(this.isDirty || this.prodDirty)) return this._wachtKlaar();
        var nu = this._voorbeeldBody();
        if (!nu || JSON.stringify(nu) !== stand) return undefined;
        if (this._lijstAntwoord(antwoord)) this._zetRekenblad(antwoord.data, true, vraag);
        return undefined;
    },
};

export { pasRekenbladToe, rekenbladMixin, weergaveQuery };
