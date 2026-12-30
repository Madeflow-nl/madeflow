/**
 * Typen zonder rekenen (COMMIT_R9b2; plan één rekenweg P5, UI-anker "het scherm wacht op de
 * server", besluit 4a van 5 dec 2026).
 *
 * Bij blur/Enter op een gram, %, koppel, batch, aantal of verlies zet het scherm alleen het
 * getypte getal in het veld en voegt het één wijziging `{veld, sleutel, waarde, eenheid}` toe aan
 * zijn lijst (sleutel = regel-id of koppel-id; contract in docs/features/recept-rekenbron.md). Het
 * voorbeeld en opslaan sturen die lijst; de server rekent (recipes/services/recept_getypt.py). Het
 * getypte veld blijft staan tot het antwoord er is, de rest wordt na 400 ms grijs; er staat nergens
 * een getal dat het scherm zelf uitrekende.
 *
 * Geen oude invoer meer (plan oude invoer weg, O1-O6): bij elk bestaand recept gaat alles wat de
 * bakker doet als wijziging of als kop (naam, bereiding, voorraad) naar de server, ook in een proef,
 * een nieuwe proef op live en een oudere versie. Een deeg dat niet eenduidig is (het rekenblad in
 * rust zegt het: `eenduidig`, `rekenwijze`) laat geen getal typen en meldt dat; de kop kan wel.
 * Een nieuw recept heeft nog geen lijst (O4).
 *
 * Typen bij N keer het recept (weergave.js, besluit productowner 9 dec 2026): een gewicht van een regel of
 * koppel gaat met `keer: N` naar de server, die het door N deelt; het veld toont wat er getypt is
 * en na het antwoord wat de server bij Nx toont. Wat niet in de lijst past, kan bij Nx niet
 * (gewichtveld.js meldt het).
 *
 * Safari 14+ compatible.
 */

import { CARD_TYPES } from '../shared/constants.js';
import { toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { sectionEditMode } from './children.js';
import { getyptPct } from './gevolg.js';
import { getalZonderIngredient, nieuwMetIngredient, weekwaterNieuw } from './getypt-nieuw.js';
import { leesGetal } from './schermgram.js';

var GRIJS_MS = 400;


/** Neemt de server de lijst voor dit recept? Volgt uit het rekenblad in rust (pure functie). */
function lijstKanVan(blad) {
    return !!blad && blad.eenduidig === true && (blad.rekenwijze === 'pct' || blad.rekenwijze === 'gram');
}

/** Een getal met hooguit *dec* decimalen (het contract), of null (pure functie). */
function getal(waarde, dec) {
    var n = parseFloat(leesGetal(String(waarde == null ? '' : waarde)));
    if (isNaN(n) || n < 0) return null;
    return parseFloat(n.toFixed(dec));
}

/**
 * De lijst met *w* erbij (pure functie). Hetzelfde veld nog een keer typen (zelfde veld, sleutel
 * en eenheid direct ervoor) vervangt dat: zo kan de bakker een geweigerd getal verbeteren.
 */
function metWijziging(lijst, w) {
    var uit = lijst.slice();
    var vorige = uit[uit.length - 1];
    if (vorige && vorige.veld === w.veld && vorige.sleutel === w.sleutel && vorige.eenheid === w.eenheid) uit.pop();
    uit.push(w);
    return uit;
}

/** Wat naar de server gaat: alleen de velden van het contract (pure functie). */
function lijstBody(lijst) {
    return lijst.map(function (w) {
        var uit = { veld: w.veld, sleutel: w.sleutel, waarde: w.waarde, eenheid: w.eenheid };
        if (w.kind != null) uit.kind = w.kind;
        if (w.ingredient != null) uit.ingredient = w.ingredient;
        if (w.keer > 1) uit.keer = w.keer;
        return uit;
    });
}

/**
 * Het subrecept-id als *card* een eigen subrecept met één ouder is waarvan een regel als
 * `kindregel` kan (sectionEditMode 'child', niet gedeeld, niet genest), anders null (pure functie).
 */
function kindVan(card) {
    if (!card || card.isNested || (card.depth || 0) > 0 || !card.linked_recipe_id) return null;
    // Een gedeeld subrecept alleen in een proef (_gedeeldBewerkbaar); de keuze "alle"/"eigen"
    // komt bij proef opslaan (O3b).
    if ((card.used_in_count || 0) >= 2 && !card._gedeeldBewerkbaar) return null;
    if (sectionEditMode(card) !== 'child') return null;
    return card.linked_recipe_id;
}

/**
 * Het subrecept-id als *rij* de koppelregel is van een subrecept dat de kiezer net als
 * voorbereiding koppelde (nog geen koppel-id), anders null (pure functie).
 */
function nieuwKoppelVan(card, rij) {
    if (!card || !rij || rij.koppel_id != null || !rij.childRef || rij.childRef.type !== 'existing') return null;
    if (card.type !== CARD_TYPES.VOORBEREIDING || !card.linked_recipe_id) return null;
    return card.linked_recipe_id;
}

/**
 * De naam van het eerste subrecept dat de kiezer net koppelde en nog geen gewicht heeft (niet
 * getypt via de oude invoer, geen `nieuw_koppel` in de lijst), anders null (pure functie).
 * Opslaan zou zo'n koppel stil laten vallen (proef: `wijzigingen: []` en "opgeslagen"; klikproef
 * 9 dec, ronde 2).
 */
function koppelZonderGewicht(cards, lijst) {
    var opId = {};
    cards.forEach(function (k) { opId[k.id] = k; });
    for (var c = 0; c < cards.length; c++) {
        if (cards[c].type !== CARD_TYPES.HOOFDDEEG) continue;
        var rijen = cards[c].ingredients || [];
        for (var r = 0; r < rijen.length; r++) {
            var rij = rijen[r];
            var kind = rij.childRef ? opId[rij.childRef.cardId] : null;
            if (!kind || !kind.linked_recipe_id || kind.type === CARD_TYPES.BASISDEEG) continue;
            if (!rij._nieuwKoppel && !kind._nogNietGeladen) continue;
            var inLijst = !!rij._nieuwSleutel && (lijst || []).some(function (w) {
                return w.veld === 'nieuw_koppel' && w.sleutel === rij._nieuwSleutel;
            });
            if (!inLijst) return kind.name || rij.name || '?';
        }
    }
    return null;
}

/**
 * Kan een gram of % op *ing* in *card* als wijziging in de lijst (pure functie)? Ook een regel die
 * alleen in een (kind)proef bestaat (negatieve regel-id): de server vertaalt die sleutel
 * (proef_getypt; koude blik 7f7b4953d, M2: het getal viel daar stil weg).
 */
function regelInLijst(card, ing) {
    var kind = kindVan(card);
    var eigen = !!card && card.type === CARD_TYPES.HOOFDDEEG && sectionEditMode(card) === 'own';
    if ((!eigen && !kind) || !ing || ing.inherited || ing.childRef || ing.regel_id == null) return false;
    return ing.regel_id !== 0;
}

/**
 * Een nieuwe eigen regel van het hoofddeeg (nog geen regel-id) die in de lijst kan als
 * `nieuwe_regel` (pure functie). Zo blijft een getypt gewicht bij een nieuw ingrediënt in de
 * rekenweg van de server en gaat het niet via de oude invoer (bakkersproef 9 dec 2026, R2: 50 g
 * notenmix werd 49 g; koude blik 9453906d4 hoog 1-2).
 */
function nieuweRegelInLijst(card, ing) {
    var eigen = !!card && card.type === CARD_TYPES.HOOFDDEEG && sectionEditMode(card) === 'own';
    return eigen && !!ing && !ing.inherited && !ing.childRef && ing.regel_id == null;
}

/**
 * Een nieuwe regel (nog geen regel-id) in een eigen subrecept dat als `kindregel` kan: in de lijst
 * als `nieuwe_kindregel` (pure functie, O3b).
 */
function nieuweKindregelInLijst(card, ing) {
    return !!kindVan(card) && !!ing && !ing.inherited && !ing.childRef && ing.regel_id == null;
}

/** Een nieuwe regel in het hoofddeeg of in een eigen subrecept (pure functie). */
function nieuwInLijst(card, ing) {
    return nieuweRegelInLijst(card, ing) || nieuweKindregelInLijst(card, ing);
}

/** Kan het gewicht van subrecept-kaart *card* (koppelregel *rij*) in de lijst (pure functie)? */
function koppelInLijst(card, rij) {
    if (!card || !rij || rij.inherited) return false;
    // Het basisdeeg is de rest: de server zegt dat zijn gewicht vanzelf volgt (O3b).
    if (card.type === CARD_TYPES.BASISDEEG) return rij.koppel_id != null;
    return rij.koppel_id != null || !!nieuwKoppelVan(card, rij);
}

/** Productievelden van het zijpaneel en hun wijziging. */
var PRODUCTIE = { quantity: 'aantal', productionLoss: 'productieverlies', bakeLoss: 'bakverlies', batchG: 'batch', batchInvoer: 'per_batch' };

/** De melding bij een getal dat niet kan, per productieveld. */
var PRODUCTIE_FOUT = {
    aantal: function () { return gettext('Vul een heel aantal van 1 of meer in.'); },
    batch: function () { return gettext('Vul een batchgrootte groter dan 0 in.'); },
    productieverlies: function () { return gettext('Vul een percentage in, of laat het leeg voor de standaard.'); },
    bakverlies: function () { return gettext('Vul een percentage in, of laat het leeg voor de standaard.'); },
};

/** De wijziging voor een productieveld, of null als die niet in de lijst past (pure functie). */
function productieWijziging(veld, waarde) {
    var naam = PRODUCTIE[veld];
    if (!naam) return null;
    if (naam === 'per_batch') return { veld: naam, sleutel: '', waarde: waarde ? 1 : 0, eenheid: '' };
    var leeg = String(waarde == null ? '' : waarde).trim() === '';
    if (naam === 'aantal') {
        var n = getal(waarde, 4);
        return n != null && n >= 1 && n === Math.floor(n) ? { veld: naam, sleutel: '', waarde: n, eenheid: '' } : null;
    }
    if (naam === 'batch') {
        var g = getal(waarde, 2);
        return g > 0 ? { veld: naam, sleutel: '', waarde: g, eenheid: 'g' } : null;
    }
    // Een leeg verlies volgt de standaard van de bakkerij.
    var pct = leeg ? null : getal(waarde, 4);
    return leeg || pct != null ? { veld: naam, sleutel: '', waarde: pct, eenheid: 'pct' } : null;
}

/**
 * Per eigen regel waarvan de bakker een ander ingrediënt koos dan geladen: een `wissel` (pure
 * functie, O2b). Een nieuwe regel telt niet (die gaat als `nieuwe_regel`).
 */
function wisselsVan(cards) {
    var uit = [];
    cards.forEach(function (card) {
        (card.ingredients || []).forEach(function (ing) {
            if (!regelInLijst(card, ing) || ing._ingGeladen == null || !ing.ingredient_id) return;
            if (ing.ingredient_id === ing._ingGeladen) return;
            var w = { veld: 'wissel', sleutel: String(ing.regel_id), waarde: null, eenheid: '', ingredient: ing.ingredient_id };
            var kind = kindVan(card);
            if (kind) w.kind = kind;
            uit.push(w);
        });
    });
    return uit;
}

/**
 * Houdt het gekozen ingrediënt bij de naam (pure functie op de regel; race uit de herbeoordeling
 * van 9453906d4): een nieuw gekozen ingrediënt onthoudt zijn naam; verandert daarna alleen de naam
 * (de bakker typt verder, het voorstel is nog onderweg), dan hoort het oude ingrediënt er niet meer
 * bij. Het getal wacht dan tot het nieuwe ingrediënt er is (_lijstWacht), in plaats van met het
 * oude ingrediënt als `nieuwe_regel` mee te gaan (Notenmix gekozen, "Pinda" getypt, 60 g: er werd
 * Notenmix 60 g opgeslagen).
 */
function ingredientBijNaam(ing) {
    if (ing.ingredient_id && ing.ingredient_id !== ing._idGezien) {
        ing._idGezien = ing.ingredient_id;
        ing._naamGezien = ing.name;
        return;
    }
    if (ing.ingredient_id && ing.name !== ing._naamGezien) {
        ing.ingredient_id = null;
        ing._idGezien = null;
    }
}

/** De kop van het scherm (pure functie, O2b): naam, categorie, bereiding, voorraad en uitgang. */
function kopVan(state, stappen) {
    var bereiding = (stappen || []).filter(function (s) {
        return s && String(s.instruction || '').trim();
    }).map(function (s) {
        return {
            instruction: String(s.instruction).trim(),
            duration_minutes: s.duration_minutes != null ? s.duration_minutes : null,
            temperature: s.temperature != null ? s.temperature : null,
        };
    });
    return {
        naam: String(state.recipeName || '').trim(),
        categorie: state.categoryId || null,
        bereiding: bereiding,
        houd_voorraad: !!state.houdVoorraad,
        uitgang: state.uitgang || 'verkoop',
    };
}

function getyptState(state) {
    state._lijst = [];
    state._lijstKan = false;
    // Wat het rekenblad in rust zei: null (nog niet binnen), 'ok', 'niet_eenduidig' of 'mislukt'.
    state._lijstBlad = null;
    state._lijstFout = null;
    state._nieuwTeller = 0;
    // De kop (naam, categorie, bereiding, voorraad) is gewijzigd: hij gaat mee bij opslaan (O2b).
    state._kop = false;
    state._wachtUid = null;
    state._grijs = false;
    state._grijsTimer = null;
    return state;
}

var getyptMixin = {
    /**
     * Gaat wat de bakker doet als wijziging naar de server? Altijd (O6, O4): bij elk bestaand
     * recept (live, een proef, een nieuwe proef op live, een oudere versie) en bij een nieuw recept
     * (de server rekent met de regel "leeg vel"). Alleen een weggegooide versie niet.
     */
    lijstModus: function () {
        var versie = this.openVersie;
        return !versie || versie.status !== 'weggegooid';
    },

    /**
     * Kan de server nu met getallen rekenen? Zegt het rekenblad in rust (eenduidig en een
     * rekenwijze). Zo niet: een melding en niets getypt (O6, geen oude invoer die zelf rekent).
     * true: het getal mag de lijst in.
     */
    _rekenKan: function () {
        // Een nieuw recept heeft nog geen rekenblad in rust: de server rekent het lege vel (O4).
        if (this._lijstKan || !this.recipeId) return true;
        if (this._lijstBlad === 'niet_eenduidig') {
            toast('error', gettext('Dit deeg is niet eenduidig; zet eerst de rekenwijze vast.'));
        } else if (this._lijstBlad === 'mislukt') {
            toast('error', gettext('Berekening mislukt'));
        }
        this.cards = this.cards.slice();
        return false;
    },

    /** Na laden of opslaan: een lege lijst; of hij mag, zegt het volgende rekenblad in rust. */
    _lijstLeeg: function () {
        this._lijst = [];
        this._lijstKan = false;
        this._lijstBlad = null;
        this._lijstFout = null;
        this._kop = false;
        // Het ingrediënt van elke regel zoals geladen: kiest de bakker er een ander, dan gaat dat
        // als `wissel` mee (wisselsVan), hoe de keuze ook binnenkwam.
        (this.cards || []).forEach(function (k) {
            (k.ingredients || []).forEach(function (r) { r._ingGeladen = r.ingredient_id == null ? null : r.ingredient_id; });
        });
        this._wachtKlaar();
    },

    /**
     * Naam, categorie, bereiding, voorraad of uitgang gewijzigd (O2b): de kop gaat mee bij opslaan,
     * de lijst blijft; ook bij een deeg dat niet eenduidig is (de kop rekent niet). false bij een
     * nieuw recept (tot O4).
     */
    _lijstKop: function () {
        if (!this.lijstModus()) return false;
        this._kop = true;
        this.isDirty = true;
        return true;
    },

    /** De kop zoals hij nu op het scherm staat (de server bewaart alleen wat anders is). */
    kopBody: function () {
        var hd = (this.cards || []).filter(function (k) { return k.type === CARD_TYPES.HOOFDDEEG; })[0];
        return kopVan(this, hd ? hd.preparation_steps : []);
    },

    /** Een getal dat op een nieuwe regel wachtte op het ingrediënt: nu in de lijst (O2b). */
    _wachtNaarLijst: function () {
        var self = this;
        (this.cards || []).forEach(function (card) {
            (card.ingredients || []).forEach(function (ing) {
                if (!ing._wacht || !ing.ingredient_id || !nieuwInLijst(card, ing)) return;
                var w = ing._wacht;
                delete ing._wacht;
                if (!ing._nieuwSleutel) ing._nieuwSleutel = 'nieuw-' + (++self._nieuwTeller);
                var kind = nieuweKindregelInLijst(card, ing) ? kindVan(card) : null;
                var nieuw = { veld: kind ? 'nieuwe_kindregel' : 'nieuwe_regel', sleutel: ing._nieuwSleutel, waarde: w.waarde, eenheid: w.eenheid, ingredient: ing.ingredient_id };
                if (kind) nieuw.kind = kind;
                if (w.keer > 1) nieuw.keer = w.keer;
                self._lijst = metWijziging(self._lijst, nieuw);
            });
        });
    },

    /** Het rekenblad in rust (na laden of opslaan) zegt of de server de lijst neemt. */
    _lijstNaRust: function (blad) {
        this._lijstKan = lijstKanVan(blad);
        this._lijstBlad = this._lijstKan ? 'ok' : (blad ? 'niet_eenduidig' : 'mislukt');
        this._wachtKlaar();
    },

    /** Grijs: buiten het getypte veld, als het antwoord na 400 ms nog niet binnen is. */
    grijsRij: function (ing) {
        return !!this._grijs && !!ing && ing.uid !== this._wachtUid;
    },
    _wachtStart: function (uid) {
        var self = this;
        this._wachtKlaar();
        this._wachtUid = uid || null;
        this._grijsTimer = setTimeout(function () { self._grijs = true; }, GRIJS_MS);
    },
    _wachtKlaar: function () {
        if (this._grijsTimer) clearTimeout(this._grijsTimer);
        this._grijsTimer = null;
        this._grijs = false;
        this._wachtUid = null;
    },

    /**
     * Voeg één wijziging toe. *soort*: {productie: true} voor een productieveld (de eigen
     * vuil-vlag). *zet*: zet het getypte getal in zijn veld. Kan de server nu niet rekenen (een
     * deeg dat niet eenduidig is), dan een melding en niets (O6).
     */
    _lijstVoeg: function (w, doe, zet, uid) {
        if (!this._rekenKan()) return true;
        this._bewaarStap();
        zet();
        this._lijst = metWijziging(this._lijst, w);
        this._lijstFout = null;
        this._grammenGewijzigd = true;
        if (doe.productie) this.prodDirty = true;
        else this.isDirty = true;
        this._wachtStart(uid);
        this.cards = this.cards.slice();
        this.triggerCalculate();
        return true;
    },

    /**
     * Een gram of % op een regel. true: verwerkt (in de lijst, of een ongeldig getal genegeerd
     * zoals voorheen); false: buiten de lijst (een nieuw recept, tot O4).
     */
    _lijstTyp: function (soort, card, ing, value) {
        if (!this.lijstModus()) return false;
        if (!regelInLijst(card, ing)) {
            if (nieuwInLijst(card, ing) && ing.ingredient_id) return this._lijstNieuweRegel(soort, card, ing, value);
            // In een variant op slot wacht een getal niet: eerst een ingrediënt (variantslot.js, "4a").
            if (nieuwInLijst(card, ing) && this.wachtOpIngredient && this.wachtOpIngredient(card, ing)) return true;
            if (nieuwInLijst(card, ing)) return this._lijstWacht(soort, card, ing, value);
            // Een geërfde regel, een koppelregel of een vergrendeld subrecept: het sjabloon laat
            // daar niet typen; niets doen (geen oude invoer meer, O3b).
            return true;
        }
        var kind = kindVan(card);
        var pct = soort === 'pct';
        if (pct && ing.is_flour) return true;  // meel is het anker, zoals voorheen
        var n = getal(value, pct ? 4 : 2);
        if (n == null) return true;
        var self = this;
        var keer = pct ? 1 : this._keer();
        var w = { veld: 'regel', sleutel: String(ing.regel_id), waarde: n, eenheid: pct ? 'pct' : 'g' };
        if (keer > 1) w.keer = keer;
        if (kind) {
            w.veld = 'kindregel';
            w.kind = kind;
        }
        return this._lijstVoeg(
            w,
            { f: pct ? 'onAnyPctInput' : 'onAnyGramInput', kaart: card.id, uid: ing.uid, rest: [value] },
            function () {
                if (pct) ing.percentage = n;
                else if (keer > 1) self.toonGetypt(ing, n);
                else ing.amount_grams = n;
                self._getypt[ing.uid] = pct ? getyptPct(ing) : 'gram';
            },
            ing.uid
        );
    },

    /**
     * Een gram of % op een nieuwe regel met een gekozen ingrediënt: `nieuwe_regel` (één keer per
     * regel), daarna `regel` op dezelfde tijdelijke sleutel (de server kent hem dan).
     */
    _lijstNieuweRegel: function (soort, card, ing, value) {
        var pct = soort === 'pct';
        var n = getal(value, pct ? 4 : 2);
        if (n == null) return true;
        if (!ing._nieuwSleutel) ing._nieuwSleutel = 'nieuw-' + (++this._nieuwTeller);
        var sleutel = ing._nieuwSleutel;
        var eenheid = pct ? 'pct' : 'g';
        var keer = pct ? 1 : this._keer();
        var kind = nieuweKindregelInLijst(card, ing) ? kindVan(card) : null;
        var nieuwVeld = kind ? 'nieuwe_kindregel' : 'nieuwe_regel';
        var laatste = this._lijst[this._lijst.length - 1];
        var vervangt = !!laatste && laatste.veld === nieuwVeld && laatste.sleutel === sleutel && laatste.eenheid === eenheid;
        var al = this._lijst.some(function (w) { return w.veld === nieuwVeld && w.sleutel === sleutel; });
        var w = al && !vervangt
            ? { veld: kind ? 'kindregel' : 'regel', sleutel: sleutel, waarde: n, eenheid: eenheid }
            : { veld: nieuwVeld, sleutel: sleutel, waarde: n, eenheid: eenheid, ingredient: ing.ingredient_id };
        if (kind) w.kind = kind;
        if (keer > 1) w.keer = keer;
        var self = this;
        return this._lijstVoeg(
            w,
            { f: pct ? 'onAnyPctInput' : 'onAnyGramInput', kaart: card.id, uid: ing.uid, rest: [value] },
            function () {
                if (pct) ing.percentage = n;
                else if (keer > 1) self.toonGetypt(ing, n);
                else ing.amount_grams = n;
                self._getypt[ing.uid] = pct ? getyptPct(ing) : 'gram';
            },
            ing.uid
        );
    },

    /**
     * Een getal op een nieuwe regel zonder gekozen ingrediënt (O2b): het staat in het veld en gaat
     * als `nieuwe_regel` mee zodra het ingrediënt er is (_wachtNaarLijst); niets wordt gerekend.
     */
    _lijstWacht: function (soort, card, ing, value) {
        var pct = soort === 'pct';
        var n = getal(value, pct ? 4 : 2);
        if (n == null || !this._rekenKan()) return true;
        this._bewaarStap();
        var keer = pct ? 1 : this._keer();
        if (pct) ing.percentage = n;
        else if (keer > 1) this.toonGetypt(ing, n);
        else ing.amount_grams = n;
        this._getypt[ing.uid] = pct ? getyptPct(ing) : 'gram';
        ing._wacht = { waarde: n, eenheid: pct ? 'pct' : 'g', keer: keer };
        this.isDirty = true;
        this._grammenGewijzigd = true;
        this.cards = this.cards.slice();
        return true;
    },

    /**
     * Een naam getypt of een ingrediënt gekozen. Op een nieuwe regel van het hoofddeeg die nog
     * niets in de lijst heeft, blijft het scherm in de lijst (de regel telt pas met een getal);
     * anders de oude invoer, zoals voorheen.
     */
    naamGewijzigd: function (card, ing) {
        if (!card) card = (this.cards || []).filter(function (k) { return (k.ingredients || []).indexOf(ing) >= 0; })[0] || null;
        if (ing) ingredientBijNaam(ing);
        // In de lijst breekt een naam niets meer (O2b): een ander ingrediënt op een bestaande regel
        // gaat als `wissel` mee (wisselsVan), op een nieuwe regel telt het bij zijn getal.
        if (this.lijstModus()) {
            this.isDirty = true;
            if (card && ing && ing._ingGeladen != null && ing.ingredient_id !== ing._ingGeladen) this.triggerCalculate();
            // Een nieuwe regel met een getal in de lijst en nu een ander ingrediënt: het voorbeeld
            // rekent met het nieuwe (H1; _lijstVerzoek zet het op de wijziging).
            else if (ing && ing._nieuwSleutel && ing.ingredient_id && this._nieuwIngredientAnders(ing)) this.triggerCalculate();
            return;
        }
        this.markDirty();
    },

    /** Draagt de `nieuwe_regel` van *ing* in de lijst een ander ingrediënt dan het scherm? */
    _nieuwIngredientAnders: function (ing) {
        return (this._lijst || []).some(function (w) {
            return (w.veld === 'nieuwe_regel' || w.veld === 'nieuwe_kindregel') && w.sleutel === ing._nieuwSleutel && w.ingredient !== ing.ingredient_id;
        });
    },

    /**
     * Het gewicht van een subrecept in het hoofddeeg (het koppel). Een subrecept dat de kiezer net
     * koppelde (nog geen koppel-id) wordt bij zijn eerste gewicht `nieuw_koppel` met een eigen
     * tijdelijke sleutel; nog eens typen vervangt dat gewicht (R9d).
     */
    _lijstKoppel: function (card, value) {
        if (!this.lijstModus()) return false;
        var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
        var nieuw = nieuwKoppelVan(card, rij);
        // Een geërfde koppeling of een kaart zonder koppelregel: niets (geen oude invoer meer, O3b).
        if (!koppelInLijst(card, rij)) return true;
        var n = getal(value, 2);
        if (n == null) return true;
        var self = this;
        var keer = this._keer();
        var w = { veld: 'koppel', sleutel: String(rij.koppel_id), waarde: n, eenheid: 'g' };
        if (nieuw) {
            if (!rij._nieuwSleutel) rij._nieuwSleutel = 'nieuw-' + (++this._nieuwTeller);
            w = { veld: 'nieuw_koppel', sleutel: rij._nieuwSleutel, waarde: n, eenheid: 'g', kind: nieuw };
        }
        if (keer > 1) w.keer = keer;
        return this._lijstVoeg(
            w,
            {},
            function () {
                if (keer > 1) self.toonGetypt(rij, n);
                else rij.amount_grams = n;
                self._getypt[rij.uid] = 'gram';
            },
            rij.uid
        );
    },

    /** Hoeveel keer het recept de tabel toont, waarbij de bakker een gewicht typt (weergave.js). */
    _keer: function () {
        var n = this.weergaveGetoond ? this.weergaveGetoond() : 1;
        return n > 1 ? n : 1;
    },

    /**
     * Kan een gewicht nu via de lijst (bij Nx de enige weg)? *ing*: de regel in *card*; zonder
     * *ing* het gewicht van subrecept-kaart *card* (het koppel).
     */
    _lijstGewichtKan: function (card, ing) {
        if (!this.lijstModus()) return false;
        if (ing) return regelInLijst(card, ing);
        return koppelInLijst(card, this._koppelRijVan ? this._koppelRijVan(card) : null);
    },

    /** Een eigen regel weghalen. */
    _lijstWeg: function (card, ing) {
        if (!this.lijstModus()) return false;
        if (ing && !ing.childRef && ing.regel_id == null && ing.ingredient_id == null && !String(ing.name || '').trim()) {
            // Een lege regel (nooit gevuld) weghalen: geen wijziging.
            this._bewaarStap();
            card.ingredients.splice(card.ingredients.indexOf(ing), 1);
            this.cards = this.cards.slice();
            return true;
        }
        if (nieuwInLijst(card, ing)) {
            // Een nieuwe regel weghalen: zijn wijzigingen uit de lijst, de regel van het scherm.
            var sleutel = ing._nieuwSleutel;
            this._bewaarStap();
            if (sleutel) this._lijst = this._lijst.filter(function (w) { return w.sleutel !== sleutel; });
            card.ingredients.splice(card.ingredients.indexOf(ing), 1);
            this.cards = this.cards.slice();
            this.triggerCalculate();
            return true;
        }
        // Een geërfde regel, een koppelregel of een vergrendeld subrecept: niet weg te halen (O3b).
        if (!regelInLijst(card, ing)) return true;
        var kind = kindVan(card);
        var weg = { veld: kind ? 'verwijder_kindregel' : 'verwijder_regel', sleutel: String(ing.regel_id), waarde: null, eenheid: '' };
        if (kind) weg.kind = kind;
        return this._lijstVoeg(
            weg,
            {},
            function () {
                var i = card.ingredients.indexOf(ing);
                if (i >= 0) card.ingredients.splice(i, 1);
            },
            null
        );
    },

    /** De sleutel en het subrecept van een regel voor weekwater, volgorde of wissel; null als het niet kan. */
    _regelSleutel: function (card, ing) {
        if (!ing || ing.childRef || ing.inherited) return null;
        if (regelInLijst(card, ing)) return { sleutel: String(ing.regel_id), kind: kindVan(card) };
        if (nieuweRegelInLijst(card, ing) && ing._nieuwSleutel) return { sleutel: ing._nieuwSleutel, kind: null };
        return null;
    },

    /** Weekwater aan of uit (O2b): een wijziging, geen getal verandert. */
    _lijstWeekwater: function (card, ing) {
        if (!this.lijstModus()) return false;
        if (nieuwInLijst(card, ing)) {
            // Een nieuwe regel (hoofddeeg of subrecept): de vlag; hij gaat mee als `weekwater` op
            // de sleutel van de nieuwe regel zodra die er is (weekwaterNieuw, M4).
            this._bewaarStap();
            ing.is_weekwater = !ing.is_weekwater;
            this.isDirty = true;
            if (ing._nieuwSleutel) this.triggerCalculate();
            return true;
        }
        var plek = this._regelSleutel(card, ing);
        if (!plek) return true;
        var aan = !ing.is_weekwater;
        var w = { veld: 'weekwater', sleutel: plek.sleutel, waarde: aan ? 1 : 0, eenheid: '' };
        if (plek.kind) w.kind = plek.kind;
        return this._lijstVoeg(w, {}, function () {
            ing.is_weekwater = aan;
        }, null);
    },

    /** Een regel slepen naar plek *naar* in de kaart (O2b): een wijziging, geen getal verandert. */
    _lijstVolgorde: function (card, van, naar) {
        if (!this.lijstModus()) return false;
        var ing = card.ingredients[van];
        var plek = this._regelSleutel(card, ing);
        // Een subrecept (koppelregel) of een geërfde regel versleep je niet in de lijst.
        if (!plek) return true;
        var rijen = card.ingredients.slice();
        rijen.splice(van, 1);
        rijen.splice(naar, 0, ing);
        var positie = rijen.filter(function (r) { return !r.childRef && !r.inherited; }).indexOf(ing);
        var w = { veld: 'volgorde', sleutel: plek.sleutel, waarde: positie, eenheid: '' };
        if (plek.kind) w.kind = plek.kind;
        var self = this;
        return this._lijstVoeg(w, {}, function () {
            self._zetVolgorde(card, ing, naar);
        }, null);
    },

    /** Zet regel *ing* op plek *naar* in *card* (alleen het scherm). */
    _zetVolgorde: function (card, ing, naar) {
        card.ingredients.splice(card.ingredients.indexOf(ing), 1);
        card.ingredients.splice(naar, 0, ing);
        this.isDirty = true;
    },

    /**
     * Het kruisje op een subrecept (O3b): een opgeslagen koppel wordt `verwijder_koppel`; een net
     * gekozen subrecept (nog niet opgeslagen) gaat met zijn wijzigingen uit de lijst.
     */
    _lijstSubreceptWeg: function (card, weg) {
        if (!this.lijstModus()) return false;
        var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
        var self = this;
        var haalWeg = function () {
            // Eerdere wijzigingen in dat subrecept gaan mee uit de lijst; na de stap, zodat Stap
            // terug ze terugzet (koude blik 7f7b4953d, M6).
            var kinderen = {};
            self.cards.forEach(function (c) { if (weg[c.id] && c.linked_recipe_id) kinderen[c.linked_recipe_id] = true; });
            self._lijst = self._lijst.filter(function (w) { return !(w.kind != null && kinderen[w.kind] && w.veld !== 'nieuw_koppel'); });
            var hoofddeeg = self._hoofddeegCard();
            hoofddeeg.ingredients = hoofddeeg.ingredients.filter(function (r) {
                return !(r.childRef && weg[r.childRef.cardId]);
            });
            self.cards = self.cards.filter(function (c) { return !weg[c.id]; });
        };
        if (rij && rij.koppel_id != null) {
            return this._lijstVoeg(
                { veld: 'verwijder_koppel', sleutel: String(rij.koppel_id), waarde: null, eenheid: '' },
                {},
                haalWeg,
                null
            );
        }
        this._bewaarStap();
        var sleutel = rij && rij._nieuwSleutel;
        if (sleutel) this._lijst = this._lijst.filter(function (w) { return w.sleutel !== sleutel; });
        haalWeg();
        this.isDirty = true;
        this.triggerCalculate();
        return true;
    },

    /** Het batchgewicht per batch (de kop). */
    _lijstBatch: function (gram, waarde) {
        if (!this.lijstModus()) return false;
        var self = this;
        return this._lijstVoeg(
            { veld: 'batch', sleutel: '', waarde: parseFloat(gram.toFixed(2)), eenheid: 'g' },
            {},
            function () { self.rekenbladBatch = gram; },
            null
        );
    },

    /** Het basisdeegveld van een variant (children.js): de batch komt van de server. */
    _lijstBasisdeeg: function (gram) {
        if (!this.lijstModus()) return false;
        return this._lijstVoeg(
            { veld: 'basisdeeg', sleutel: '', waarde: parseFloat(gram.toFixed(2)), eenheid: 'g' },
            {},
            function () {},
            null
        );
    },

    /** Aantal, verlies of het batchgewicht per stuk (zijpaneel). */
    _lijstProd: function (veld, value) {
        if (!this.lijstModus()) return false;
        var w = productieWijziging(veld, value);
        var self = this;
        if (!w) {
            // Een getal dat niet kan (geen heel aantal, batch 0): een melding en het vak toont weer
            // wat het recept heeft (koude blik 7f7b4953d, L1; plan O2b "melding").
            if (PRODUCTIE_FOUT[PRODUCTIE[veld]]) toast('error', PRODUCTIE_FOUT[PRODUCTIE[veld]]());
            var oud = this[veld];
            this[veld] = oud === '' ? null : '';
            if (this.$nextTick) this.$nextTick(function () { self[veld] = oud; }); else this[veld] = oud;
            return true;
        }
        return this._lijstVoeg(w, { productie: true }, function () {
            self[veld] = typeof value === 'string' && veld !== 'batchInvoer' ? leesGetal(value) : value;
        }, null);
    },

    /**
     * Staat er een net gekozen subrecept zonder gewicht in het scherm (of een lege regel in een
     * variant op slot): melden en true (niet opslaan); het subrecept blijft in beeld. Voor elke opslag, lijst of oude invoer.
     */
    _meldKoppelZonderGewicht: function () {
        // Ook een lege regel in een variant op slot (variantslot.js, "4a"): vóór een nieuwe proef
        // op de server ontstaat (maakProefEnBewaar), net als een subrecept zonder gewicht.
        if (this._meldLegeRegelOpSlot && this._meldLegeRegelOpSlot()) return true;
        var naam = koppelZonderGewicht(this.cards || [], this._lijst || []);
        if (naam == null) return false;
        toast('error', zin(gettext('Geef %(naam)s eerst een gewicht en sla dan op.'), { naam: naam }));
        return true;
    },

    /** De body voor het voorbeeld en opslaan, of null als de lijst nu niet geldt. */
    _lijstVerzoek: function (metKop) {
        if (!this.lijstModus()) return null;
        this._wachtNaarLijst();
        // Het ingrediënt van een nieuwe regel zoals het nu op het scherm staat (H1).
        // Zonder ingrediënt (naam veranderd, nog niets gekozen) wacht die regel; opslaan kan dan niet.
        var nieuw = nieuwMetIngredient(this.cards, this._lijst);
        if (metKop && getalZonderIngredient(this.cards)) {
            toast('error', gettext('Er staat een gewicht op een regel zonder ingrediënt. Kies een ingrediënt of haal de regel weg.'));
            return null;
        }
        if (metKop && nieuw.zonder.length) {
            toast('error', zin(gettext('Kies eerst een ingrediënt voor %(naam)s.'), { naam: nieuw.zonder.join(', ') }));
            return null;
        }
        // Ook leeg (een lege regel erbij, of alles terug): de server geeft dan het rekenblad. Een
        // ander ingrediënt op een regel gaat vooraan (O2a/O2b): de sleutel blijft dezelfde.
        var lijst = nieuw.lijst.concat(weekwaterNieuw(this.cards, nieuw.lijst));
        var body = { wijzigingen: wisselsVan(this.cards || []).concat(lijstBody(lijst)) };
        // De kop rekent niet: alleen bij opslaan (O2b); een nieuw recept stuurt hem altijd mee bij
        // aanmaken (de naam, O4).
        if (metKop && (this._kop || !this.recipeId)) body.kop = this.kopBody();
        return body;
    },

    /** Het antwoord op een voorbeeld met de lijst: zet het op het scherm, of meld de weigering. */
    _lijstAntwoord: function (antwoord) {
        this._wachtKlaar();
        if (!antwoord) {
            // Geen antwoord (netwerk, time-out): de bestaande melding; opslaan kan, de server
            // rekent dan opnieuw.
            toast('error', gettext('Berekening mislukt'));
            return false;
        }
        if (!antwoord.ok || !antwoord.data) {
            // Een weigering (V-rest0, K3): de melding van de server, het getypte veld blijft en
            // opslaan blijft uit tot de bakker het verbetert.
            this._lijstFout = (antwoord.data && antwoord.data.error) || gettext('Berekening mislukt');
            toast('error', this._lijstFout);
            return false;
        }
        this._lijstFout = null;
        return true;
    },
};

export { getyptMixin, getyptState, ingredientBijNaam, kindVan, kopVan, nieuweKindregelInLijst, koppelInLijst, koppelZonderGewicht, lijstBody, lijstKanVan, metWijziging, nieuweRegelInLijst, nieuwKoppelVan, productieWijziging, regelInLijst, wisselsVan };
