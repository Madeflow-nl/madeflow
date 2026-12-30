/**
 * Receptversies: vergelijkkolom op het receptscherm (ADR-0023, PLAN_RECEPT_VERSIES B8c).
 *
 * De grammen van een andere versie grijs naast de grammen op het scherm, met een verschil-pil
 * en "aangepast" (zelf getypt) of "meegeschaald". Bron: GET versies/<id>/grammen/.
 * Mixin op de Alpine-component van recipe-detail/index.js. Safari 14+ compatible.
 */

import { apiGet } from '../shared/fetch.js';
import { gewichtTekst, schermGram } from './schermgram.js';
import { gettext } from '../shared/taal.js';

var BASE = '/recipes/api/recipes/';

/**
 * Factor van de meting naar de batch van het scherm. Kent het scherm een doeldeeg (per batch) en
 * de meting haar totaal, dan is dat de verhouding; een batch is geen heel aantal stuks. Anders de
 * verhouding van de aantallen, zoals voorheen.
 */
function schaalNaarScherm(meting, aantalScherm, doelScherm) {
    var totaal = parseFloat(meting.totaal_deeg);
    if (doelScherm > 0 && totaal > 0) return doelScherm / totaal;
    return (aantalScherm || 1) / (meting.aantal || 1);
}

/**
 * Gram van de vergelijkversie voor een schermrij (pure functie), op de batch van het scherm.
 * *meting*: antwoord van versies/<id>/grammen/. *receptId*: het recept waar de regel in staat.
 */
function vergelijkGram(meting, receptId, naam, aantalScherm, doelScherm) {
    var gram = metingGram(meting, receptId, naam);
    return gram == null ? null : gram * schaalNaarScherm(meting, aantalScherm, doelScherm);
}

/** Gram van een regel in de meting, op de schaal van de meting zelf (pure functie). */
function metingGram(meting, receptId, naam) {
    if (!meting || !meting.regels) return null;
    for (var i = 0; i < meting.regels.length; i++) {
        var r = meting.regels[i];
        if (r.recept_id === receptId && r.naam === naam) return parseFloat(r.gram);
    }
    return null;
}

/** Totaal van een onderdeel (hele tak) in de vergelijkversie, op de batch van het scherm. */
function vergelijkOnderdeel(meting, receptId, aantalScherm, doelScherm) {
    if (!meting || !meting.onderdelen) return null;
    var g = meting.onderdelen[String(receptId)];
    if (g === undefined) return null;
    return parseFloat(g) * schaalNaarScherm(meting, aantalScherm, doelScherm);
}

/**
 * Verschil als tekst met teken (pure functie): "+2", "−0,3" of '' als beide getallen op het
 * scherm gelijk afronden (schermgram.js: onder 20 g één decimaal, anders heel). Zo geeft
 * afrondingsruis (390 getypt, 390,5 berekend) geen pil.
 */
function verschilTekst(nu, toen) {
    if (nu == null || toen == null || isNaN(nu) || isNaN(toen)) return '';
    var d = schermGram(nu) - schermGram(toen);
    if (Math.abs(d) < 0.05) return '';
    // Vanaf een kilo in kilo's, net als de kolom ernaast ("+2,000 kg"); daaronder het kale getal.
    var getal = Math.abs(d) >= 999.5 ? gewichtTekst(Math.abs(d)) : String(Math.round(Math.abs(d) * 10) / 10).replace('.', ',');
    return (d > 0 ? '+' : '−') + getal;
}

/**
 * De schaal van de meting naar het scherm (pure functie), voor de hele vergelijkkolom.
 * Met een doeldeeg op het scherm (per batch: de som van de grammen) zijn er twee kandidaten: op
 * het doeldeeg (de vergelijkversie stond op een andere batch: 25 kg naast 50 kg) of op het
 * aantal (dezelfde batch, en de bakker typte er net 2 kg water bij). De kandidaat waarbij de meeste regels gelijk blijven wint; bij
 * gelijke stand het doeldeeg. Zonder die keuze kreeg in het ene of het andere geval elke regel
 * een pil (koude blik 4 dec 2026).
 * *rijen*: de eigen regels van het hoofddeeg zoals het scherm ze toont, {receptId, naam, gram}.
 */
function kiesSchaal(meting, rijen, aantalScherm, doelScherm) {
    var opAantal = schaalNaarScherm(meting, aantalScherm);
    var opDoel = schaalNaarScherm(meting, aantalScherm, doelScherm);
    if (!(doelScherm > 0) || Math.abs(opDoel - opAantal) < 1e-9) return opAantal;
    var gelijk = function (factor) {
        var aantal = 0;
        for (var i = 0; i < (rijen || []).length; i++) {
            var toen = metingGram(meting, rijen[i].receptId, rijen[i].naam);
            if (toen != null && rijen[i].gram != null && verschilTekst(rijen[i].gram, toen * factor) === '') aantal++;
        }
        return aantal;
    };
    return gelijk(opDoel) >= gelijk(opAantal) ? opDoel : opAantal;
}

function _gram(x) {
    if (x == null || isNaN(x)) return '';
    // Met eenheid: de kolom ernaast staat in kilo's of grammen (schermgram.js).
    return gewichtTekst(x);
}


var versieVergelijkMixin = {
    zetVergelijk: async function (v) {
        var meting = await apiGet(BASE + this.recipeId + '/versies/' + v.id + '/grammen/');
        if (!meting) return;
        this.vergelijkId = v.id;
        this.vergelijkLabel = v.status === 'proef' ? v.naam : 'v' + v.nummer;
        this.vergelijkGrammen = meting;
    },
    stopVergelijk: function () {
        this.vergelijkId = null;
        this.vergelijkLabel = '';
        this.vergelijkGrammen = null;
    },
    vergelijkActief: function () {
        return !!this.vergelijkGrammen;
    },
    _receptVanRij: function (section, ing) {
        if (ing && ing.inherited && section.source && section.source.recipeId) return section.source.recipeId;
        return section.linked_recipe_id || this.recipeId;
    },
    /** De schaal van de vergelijkversie naar dit scherm (kiesSchaal), over de eigen regels. */
    _vglFactor: function () {
        var meting = this.vergelijkGrammen;
        var hoofddeeg = this._hoofddeegCard ? this._hoofddeegCard() : null;
        var rijen = [];
        var regels = hoofddeeg ? hoofddeeg.ingredients : [];
        for (var i = 0; i < regels.length; i++) {
            if (regels[i].childRef) continue;
            rijen.push({ receptId: this._receptVanRij(hoofddeeg, regels[i]), naam: regels[i].name, gram: this.rowGrams(hoofddeeg, regels[i]) });
        }
        // Per batch zijn de grammen op het scherm zelf de batch (batchkopGram); per stuk schaalt
        // de kolom op het aantal.
        var doel = meting && this.batchInvoer && this.batchkopGram ? this.batchkopGram() : null;
        return kiesSchaal(meting, rijen, parseInt(this.quantity, 10) || 1, doel);
    },
    _vglRij: function (section, ing) {
        var meting = this.vergelijkGrammen;
        if (!meting) return null;
        var factor = this._vglFactor();
        if (ing.childRef && ing.childRef.recipeId) {
            var deel = meting.onderdelen ? meting.onderdelen[String(ing.childRef.recipeId)] : undefined;
            return deel === undefined ? null : parseFloat(deel) * factor;
        }
        var gram = metingGram(meting, this._receptVanRij(section, ing), ing.name);
        return gram == null ? null : gram * factor;
    },
    /**
     * Een gewicht bij N keer het recept (weergave.js): de versie naast nu rekent in het scherm
     * (uitzondering in slot 3, VOOR_PO punt 9); N keer, net als de server de tabel toont.
     */
    _vglWg: function (gram) {
        if (gram == null) return gram;
        var g = parseFloat(gram);
        return isNaN(g) ? gram : g * (this.weergaveGetoond ? this.weergaveGetoond() : 1);
    },
    vglRijGram: function (section, ing) {
        return _gram(this._vglWg(this._vglRij(section, ing)));
    },
    vglRijVerschil: function (section, ing) {
        return verschilTekst(this._vglWg(this.rowGrams(section, ing)), this._vglWg(this._vglRij(section, ing)));
    },
    /** "aangepast" als de bakker dit getal typte, anders "meegeschaald" (alleen bij verschil). */
    vglRijLabel: function (section, ing) {
        // Alleen over wat je nu aan het bewerken bent; tussen twee opgeslagen versies zegt het
        // niets (zout in v2 heette anders "meegeschaald", testbakkerij 26 nov 2026).
        if (!this.isDirty || !this.vglRijVerschil(section, ing)) return '';
        // Getypt in deze ronde (getypt.js zet _getypt): de oude vlag _touched zet niemand meer.
        return this._getypt && this._getypt[ing.uid] ? gettext('aangepast') : gettext('meegeschaald');
    },
    _vglSectie: function (section) {
        if (!this.vergelijkGrammen) return null;
        var rid = section.linked_recipe_id || this.recipeId;
        var deel = this.vergelijkGrammen.onderdelen ? this.vergelijkGrammen.onderdelen[String(rid)] : undefined;
        return deel === undefined ? null : parseFloat(deel) * this._vglFactor();
    },
    vglSectieGram: function (section) {
        return _gram(this._vglWg(this._vglSectie(section)));
    },
    vglSectieVerschil: function (section) {
        var totaal = 0;
        var gezien = false;
        for (var i = 0; i < section.ingredients.length; i++) {
            var g = this.rowGrams(section, section.ingredients[i]);
            if (g != null) { totaal += g; gezien = true; }
        }
        return gezien ? verschilTekst(this._vglWg(totaal), this._vglWg(this._vglSectie(section))) : '';
    },
};

/** Begin-state (index.js). */
function versieVergelijkState(state) {
    state.vergelijkId = null;
    state.vergelijkLabel = '';
    state.vergelijkGrammen = null;
    return state;
}

export { kiesSchaal, vergelijkGram, vergelijkOnderdeel, verschilTekst, versieVergelijkMixin, versieVergelijkState };
