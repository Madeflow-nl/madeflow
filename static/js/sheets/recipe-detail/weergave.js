/**
 * De weergave-keuze van het receptscherm: "Toon het recept voor 1x, 10x, 20x, 50x of een eigen
 * aantal" (idee de productowner 6 dec 2026; mockup-weergave-aantal-6-dec-2026.html in de vault).
 *
 * Besluit productowner 9 dec 2026: het receptscherm gaat alleen over het recept. 1x is het recept zoals
 * de bakker het invoerde (de batch); Nx is N keer dat recept, per batch en per stuk gelijk. Geen
 * product, geen afweeggewicht, geen stuks van een product: die horen bij werkvel en product.
 *
 * De server rekent (klikproef 9 dec, hoog a en b; besluit 1a): bij Nx vraagt het scherm het
 * rekenblad en elk voorbeeld met `{keer: N}` en toont wat er terugkomt (`rekenbladWeergave`: per
 * regel en koppel de grammen, het deeg, het meel en de kostprijs, `rekenblad_weergave.py`). Bij 1x
 * is het scherm het recept zelf, zonder extra verzoek. De gemarkeerde knop is het aantal van het
 * antwoord, zodat er nooit een aantal aan staat dat de tabel niet toont.
 *
 * Typen bij Nx: het scherm stuurt het getypte gewicht met N mee (`keer`, getypt.js) en de server
 * deelt het door N; het scherm rekent niets terug. Een gewicht dat niet in de lijst getypte
 * wijzigingen past (de terugval), kan alleen bij 1x.
 *
 * Alleen weergave: het aantal staat niet in het recept en verandert de productie niet; het blijft
 * per recept in de browser bewaard.
 */
import { gettext, ngettext, zin } from '../shared/taal.js';
import { gewichtTekst } from './schermgram.js';

var KEUZES_STUK = [1, 10, 20, 50];
var KEUZES_BATCH = [1, 2, 5, 10];
var AANTAL_MAX = 9999;

/** Een getypt aantal: een heel getal van 1 t/m 9999, anders null (pure functie). */
function leesAantal(invoer) {
    var tekst = String(invoer == null ? '' : invoer).trim();
    if (!/^\d+$/.test(tekst)) return null;
    var n = parseInt(tekst, 10);
    return n >= 1 && n <= AANTAL_MAX ? n : null;
}

/** De regel onder de knoppen (pure functie): "16,80 kg deeg"; leeg zonder deeg. */
function weergaveSom(o) {
    if (!(o.deeg > 0)) return '';
    return zin(gettext('%(gewicht)s deeg'), { gewicht: gewichtTekst(o.deeg) });
}

/**
 * Het label van de kostprijs in het zijpaneel (pure functie), naar de weergave-keuze (productowner 7 dec
 * 2026). *o*: {aantal, batch}: per batch in batches, anders in keer het recept.
 */
function kostLabel(o) {
    var n = o.aantal >= 1 ? o.aantal : 1;
    if (o.batch) return zin(ngettext('Grondstoffen voor %(n)s batch', 'Grondstoffen voor %(n)s batches', n), { n: n });
    return n === 1 ? gettext('Grondstoffen voor het recept') : zin(gettext('Grondstoffen voor %(n)s keer het recept'), { n: n });
}

function _sleutel(recipeId) {
    return 'rd-weergave-' + recipeId;
}

// Het scherm opent altijd op 1x (VOOR_PO punt 9; klikproef 9 dec 2026, ronde 2): de keuze wordt
// niet meer in de browser bewaard. Een sleutel van vroeger wordt één keer per recept opgeruimd.
var _opgeruimd = {};

function _ruimOp(recipeId) {
    if (_opgeruimd[recipeId]) return;
    _opgeruimd[recipeId] = true;
    try {
        window.localStorage.removeItem(_sleutel(recipeId));
    } catch (e) { /* zonder opslag: niets op te ruimen */ }
}

var weergaveMixin = {
    /** De keuze staat boven de ingrediënten van elk opgeslagen recept. */
    weergaveAan: function () {
        return !!this.recipeId;
    },
    weergaveKeuzes: function () {
        return this.batchInvoer ? KEUZES_BATCH : KEUZES_STUK;
    },
    /** Het gekozen aantal keer het recept: wat de bakker deze keer koos, anders 1. */
    weergaveN: function () {
        if (!this.weergaveAan()) return 1;
        _ruimOp(this.recipeId);
        return this.weergaveAantal >= 1 ? this.weergaveAantal : 1;
    },
    /** Wat het scherm de server vraagt: {keer: N}; null bij 1x (dan is het scherm het recept). */
    weergaveVraag: function () {
        var n = this.weergaveN();
        return n > 1 ? { keer: n } : null;
    },
    /** Het aantal dat de tabel nu toont: dat van het antwoord van de server, anders 1. */
    weergaveGetoond: function () {
        var w = this.rekenbladWeergave;
        return w ? w.aantal : 1;
    },
    /** Toont de tabel het recept zelf (1x, of geen weergave van de server)? */
    _weergaveGelijk: function () {
        var w = this.rekenbladWeergave;
        return !w || !!w.gelijk;
    },
    /** Het gewicht van een regel zoals de tabel het toont: van de server bij Nx, anders het recept. */
    toonGram: function (ing) {
        if (!ing) return null;
        if (this._weergaveGelijk()) return ing.amount_grams;
        var toon = this._toonOp || {};
        return Object.prototype.hasOwnProperty.call(toon, ing.uid) ? toon[ing.uid] : null;
    },
    /** Een getypt gewicht bij Nx: het veld toont het meteen, en na het antwoord wat de server zegt. */
    toonGetypt: function (ing, gram) {
        if (!ing || this._weergaveGelijk()) return;
        var toon = Object.assign({}, this._toonOp || {});
        toon[ing.uid] = gram;
        this._toonOp = toon;
    },
    /** Het meel zoals het scherm het toont: dat van de server bij Nx. */
    weergaveMeel: function (meel) {
        return this._weergaveGelijk() ? meel : this.rekenbladWeergave.meel;
    },
    weergaveKies: function (aantal) {
        var n = leesAantal(aantal);
        if (n == null) return false;
        this.weergaveAantal = n;
        if (n === 1) {
            // 1x is het recept zelf: de kaarten hebben het al, geen verzoek nodig.
            this.rekenbladWeergave = null;
            this._toonOp = {};
        } else if (this.calculateResult) {
            this.calculateResult();
        }
        return true;
    },
    /** Het eigen-vak: een ongeldig getal gaat terug naar wat er stond. */
    weergaveEigen: function (veld) {
        // Het vakje toont het aantal als de knoppen ("35x"); een getypte x aan het eind mag.
        var tekst = String(veld.value).trim().replace(/x$/i, '').trim();
        if (tekst === '') { veld.value = this.weergaveEigenTekst(); return false; }
        var gelukt = this.weergaveKies(tekst);
        veld.value = this.weergaveEigenTekst();
        if (gelukt) return true;
        if (window.showToast) window.showToast('error', gettext('Typ een heel aantal van 1 tot 9999.'));
        return false;
    },
    /** Welke knop aan staat: het aantal dat de tabel toont (hoog b), nooit alleen de keuze. */
    weergaveKnopAan: function (aantal) {
        return this.weergaveGetoond() === aantal;
    },
    weergaveIsEigen: function () {
        return this.weergaveKeuzes().indexOf(this.weergaveGetoond()) === -1;
    },
    weergaveEigenWaarde: function () {
        return this.weergaveIsEigen() ? this.weergaveGetoond() : '';
    },
    /** Wat er in het eigen-vakje staat: "35x" zoals de knoppen, of leeg (dan de plaatshouder "...x"). */
    weergaveEigenTekst: function () {
        var aantal = this.weergaveEigenWaarde();
        return aantal === '' ? '' : aantal + 'x';
    },
    /** De keuze van deze keer vergeten: terug naar 1x. */
    weergaveLaad: function () {
        this.weergaveAantal = null;
        this.rekenbladWeergave = null;
        this._toonOp = {};
    },
    /** Waar het aantal in telt: "batch(es)" per batch, anders "keer het recept". */
    weergaveEenheid: function () {
        if (this.batchInvoer) return this.weergaveGetoond() === 1 ? gettext('batch') : gettext('batches');
        return gettext('keer het recept');
    },
    /** De kostprijs voor wat de tabel toont: van de server bij Nx, anders die van het recept. */
    weergaveKost: function (batchKost) {
        var w = this._weergaveGelijk() ? null : this.rekenbladWeergave;
        var bedrag = parseFloat(w && w.kostprijs != null ? w.kostprijs : batchKost);
        return isNaN(bedrag) ? null : bedrag;
    },
    weergaveKostLabel: function () {
        return kostLabel({ aantal: this.weergaveGetoond(), batch: !!this.batchInvoer });
    },
    weergaveSomTekst: function () {
        if (!this._weergaveGelijk()) return weergaveSom({ deeg: this.rekenbladWeergave.deeg });
        // Het recept zelf: het deeg van het laatste rekenblad of voorbeeld van de server, net als bij
        // Nx. Niet zelf aantal x stuk x verlies: dat bleef na een getypt gewicht op het oude getal
        // staan (klikproef 9 dec: 926 g terwijl het subtotaal 933 g zei).
        return weergaveSom({ deeg: this.rekenbladBatch });
    },
};

function weergaveState(state) {
    // Wat de bakker deze keer koos (null = niets: 1x).
    state.weergaveAantal = null;
    // Het antwoord van de server voor Nx (rekenblad.js): wat de tabel toont; null bij 1x.
    state.rekenbladWeergave = null;
    // Per regel (uid) het getoonde gewicht bij Nx; los van de kaarten, zodat het niet meetelt in
    // wat het scherm als zijn stand onthoudt (rekenblad.js, _schermStand).
    state._toonOp = {};
}

export { KEUZES_BATCH, KEUZES_STUK, kostLabel, leesAantal, weergaveMixin, weergaveSom, weergaveState };
