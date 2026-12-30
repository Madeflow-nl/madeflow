/**
 * Terug in het receptscherm (ADR-0023, commitplan OVERZICHT_FASE_B_RUST R4; mockup
 * docs/mockups/recept_scherm_zo_wordt_het.html, akkoord productowner 27 nov 2026).
 *
 * Vóór elke wijziging (_voorMeting, productieveld, nieuwe regel) bewaart _bewaarStap de hele
 * kaartstand plus de productievelden als JSON. De eerste stap is de stand van vóór de eerste
 * wijziging: daartegen toont elke regel "was 207 g ↺" of "nieuw ↺". Stap terug zet de vorige
 * stand terug, Alles terug de eerste. Hooguit 50 stappen; de eerste blijft altijd. Na laden of
 * opslaan begint de historie opnieuw (_terugLeeg in _postLoadSetup).
 *
 * ↺ op een regel loopt via de gewone invoer (onAnyGramInput), zodat de gekozen stand ("Brood
 * blijft") ook bij terugzetten geldt. Safari 14+ compatible.
 */

import { gewichtTekst, schermGram } from './schermgram.js';

var MAX_STAPPEN = 50;

// Terug gaat over de receptuur en het rekenanker. De kop (naam, bereiding, voorraad) hoort er niet
// bij: die blijft bij Stap terug staan zoals de bakker hem zette (koude blik R4-R6, 2), en dus ook
// zijn vlag _kop, anders ging hij niet meer mee bij opslaan (koude blik 7f7b4953d, M1).
var VELDEN = [
    'finalWeight', 'batchG', 'quantity', 'productionLoss', 'bakeLoss', 'batchInvoer',
    'isDirty', 'prodDirty', '_stuksgewichtIngevuld', '_grammenGewijzigd', '_getypt',
    'maakGetypt', '_lijst', '_lijstFout',
];

/** De stand als tekst (pure functie): kaarten en productievelden, een echte kopie. */
function maakStap(state) {
    var velden = {};
    for (var i = 0; i < VELDEN.length; i++) {
        var v = state[VELDEN[i]];
        velden[VELDEN[i]] = v === undefined ? null : v;
    }
    return JSON.stringify({ cards: state.cards, velden: velden, voorraad: [state.houdVoorraad, state.uitgang] });
}

/** Bereidingsstappen per kaart-id, om ze over een teruggezette stand heen te houden (pure functie). */
function stappenPerKaart(cards) {
    var uit = {};
    for (var i = 0; i < (cards || []).length; i++) uit[cards[i].id] = cards[i].preparation_steps;
    return uit;
}

/** Grammen per regel-uid in een bewaarde stand (pure functie). */
function grammenVanStap(stap) {
    var uit = {};
    var cards = JSON.parse(stap).cards || [];
    for (var c = 0; c < cards.length; c++) {
        var rijen = cards[c].ingredients || [];
        for (var r = 0; r < rijen.length; r++) uit[rijen[r].uid] = rijen[r].amount_grams;
    }
    return uit;
}

/**
 * Wat een regel tegenover de begin-stand is (pure functie): null (gelijk of geen historie),
 * { nieuw: true } of { gram, tekst } (zoals het scherm hem toonde, met eenheid: "19,288 kg").
 */
function wasVan(begin, ing, schaal) {
    var f = schaal > 0 ? schaal : 1;
    if (!begin || !ing) return null;
    if (!Object.prototype.hasOwnProperty.call(begin, ing.uid)) return { nieuw: true };
    var oud = parseFloat(begin[ing.uid]);
    var nu = parseFloat(ing.amount_grams);
    if (isNaN(oud)) return null;
    // Gelijk zoals het er staat: met de weergave op 50x is 10,02 naast 10,04 g wel een verschil.
    if (!isNaN(nu) && schermGram(oud * f) === schermGram(nu * f)) return null;
    // exact: ↺ zet de echte begin-grammen terug, niet de afgeronde (koude blik R4-R6, 4).
    return { gram: schermGram(oud * f), tekst: gewichtTekst(oud * f), exact: oud };
}

var terugMixin = {
    /**
     * Na laden of opslaan: historie leeg. Wat de bakker typte (_getypt) blijft zolang dezelfde
     * proef open is, ook na Opslaan; een andere proef of versie begint opnieuw (koude blik R4-R6, 6).
     */
    _terugLeeg: function () {
        this.batchG = null;  // na laden of opslaan: het vak toont weer de batch van de server
        this._historie = [];
        this._beginHistorie = [];
        this._terugBegin = null;
        this._gevolgBegin = null;
        var sleutel = this.openVersie ? 'proef:' + this.openVersie.naam : (this.nieuweProefNaam ? 'proef:' + this.nieuweProefNaam : 'live:' + this.recipeId);
        if (sleutel !== this._getyptSleutel) this._getypt = {};
        this._getyptSleutel = sleutel;
    },

    /** Vóór een wijziging: de huidige stand bewaren (dubbele stand overslaan). */
    _bewaarStap: function () {
        if (!this.recipeId || !this.cards) return;
        var stap = maakStap(this);
        var h = this._historie;
        if (h.length && h[h.length - 1] === stap) return;
        if (!h.length) {
            this._terugBegin = grammenVanStap(stap);
            // Gevolg (R5, gevolg.js): de meting van vóór de eerste wijziging.
            if (this._meetStand) this._gevolgBegin = this._meetStand();
        }
        h.push(stap);
        // De beginstand ("was X", het gevolgkader) zoals hij op dit moment is; Stap terug zet hem
        // mee terug (koude blik 5 dec).
        var bh = this._beginHistorie || (this._beginHistorie = []);
        bh.push(JSON.stringify({ terug: this._terugBegin, gevolg: this._gevolgBegin }));
        // De eerste stap is het begin (was ... g, Alles terug): die blijft altijd.
        if (h.length > MAX_STAPPEN) {
            h.splice(1, 1);
            bh.splice(1, 1);
        }
    },

    _zetStand: function (stap) {
        var s = JSON.parse(stap);
        var stappen = stappenPerKaart(this.cards);
        var stappenToen = JSON.stringify(stappenPerKaart(s.cards));
        var stappenNu = JSON.stringify(stappen);
        var voorraadNu = [this.houdVoorraad, this.uitgang];
        for (var c = 0; c < s.cards.length; c++) {
            if (Object.prototype.hasOwnProperty.call(stappen, s.cards[c].id)) s.cards[c].preparation_steps = stappen[s.cards[c].id];
        }
        this.cards = s.cards;
        for (var k in s.velden) {
            if (Object.prototype.hasOwnProperty.call(s.velden, k)) this[k] = s.velden[k];
        }
        // Bereiding of voorraad sindsdien gewijzigd: dan is er nog iets om op te slaan.
        if (stappenToen !== stappenNu) this.isDirty = true;
        if (s.voorraad && JSON.stringify(s.voorraad) !== JSON.stringify(voorraadNu)) this.prodDirty = true;
        // Een gewijzigde kop (ook alleen de naam) gaat nog mee bij opslaan.
        if (this._kop) this.isDirty = true;
        this.triggerCalculate();
    },

    kanTerug: function () {
        return this._historie.length > 0;
    },

    stapTerug: function () {
        var stap = this._historie.pop();
        if (!stap) return;
        var begin = this._beginHistorie ? this._beginHistorie.pop() : null;
        this._zetStand(stap);
        if (!this._historie.length) {
            this._terugBegin = null;
            this._gevolgBegin = null;
        } else if (begin) {
            var toen = JSON.parse(begin);
            this._terugBegin = toen.terug;
            this._gevolgBegin = toen.gevolg;
        }
    },

    allesTerug: function () {
        if (!this._historie.length) return;
        var begin = this._historie[0];
        this._terugLeeg();
        this._zetStand(begin);
    },

    /** "was 207 g" of "nieuw" onder een regel; null als hij niet veranderde. */
    wasRij: function (ing) {
        return this._historie.length ? wasVan(this._terugBegin, ing, this.weergaveGetoond ? this.weergaveGetoond() : 1) : null;
    },

    /**
     * "was 155 g" bij het gewicht van een subrecept-kaart (de koppelregel in het hoofddeeg);
     * null als het niet veranderde of het subrecept nieuw is (testbakkerij R7, A).
     */
    wasKoppel: function (card) {
        var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
        var was = rij ? this.wasRij(rij) : null;
        return was && !was.nieuw ? was : null;
    },

    terugKoppel: function (card) {
        var was = this.wasKoppel(card);
        if (was) this.onCompositionInput(card, String(was.exact));
    },

    /** ↺ op één regel: terug naar zijn begin-grammen, of een nieuwe regel weer weg. */
    terugRegel: function (card, ing) {
        var was = this.wasRij(ing);
        if (!was) return;
        if (was.nieuw) {
            this._bewaarStap();
            this.removeRowAny(card, ing);
            return;
        }
        this.onAnyGramInput(card, ing, String(was.exact));
    },
};

function terugState(state) {
    // Per stuk: het batchgewicht dat de bakker sinds het laden typte (R16e, gaat als batch_g mee;
    // onProdInput rekent het niet zelf door, het voorbeeld van de server doet dat).
    state.batchG = null;
    state._historie = [];
    state._beginHistorie = [];
    state._terugBegin = null;
    state._gevolgBegin = null;
    state._getypt = {};
    state._getyptSleutel = null;
    return state;
}

export { grammenVanStap, maakStap, stappenPerKaart, terugMixin, terugState, wasVan };
