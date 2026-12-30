/**
 * De gewichtsvelden van het receptscherm: tonen in kilo of gram en een getypt gewicht inlezen.
 * De regels zelf (vanaf 1000 g in kg, de eenheid van het veld, de vangrail bij een onmogelijk
 * getal) staan als pure functies in schermgram.js; dit is de bedrading naar het scherm.
 */
import { gettext, zin } from '../shared/taal.js';
import { eenheidIn, getalIn, gewichtEenheid, leesGewicht } from './schermgram.js';
import { isSubSection } from './sections.js';
import { CARD_TYPES } from '../shared/constants.js';

/**
 * Een gekoppeld subrecept zonder één regel met een naam (net aangemaakt, of opgeslagen met
 * alleen een gewicht). Het laden zet er een lege invulregel in; die telt niet als regel.
 */
function leegSubrecept(card) {
    if (!card || !card.linked_recipe_id) return false;
    var rijen = card.ingredients || [];
    for (var i = 0; i < rijen.length; i++) {
        if (rijen[i].childRef || (rijen[i].name && String(rijen[i].name).trim())) return false;
    }
    return true;
}

/**
 * Een eigen extra van een variant in de kaart van het basisdeeg (pure functie). Het hoofddeeg van
 * een variant is het basisdeeg; wat de variant zelf heeft, staat in de data op die kaart maar niet
 * in dat blok:
 * - de koppelregel van een eigen subrecept (Rozijnen geweld) heeft een eigen blok; anders stond de
 *   extra er twee keer en was het subtotaal Hoofddeeg 1,070 kg in plaats van het basisdeeg van
 *   920 g (sessie Film, 7 dec 2026, variant 937);
 * - een eigen losse regel (Rozijnen 250 g) staat in het blok "Extra voor dit brood", naast het
 *   deeg (productowner 11 dec 2026, "1 ok" = a): in het gedeelde deeg leek hij bij het deeg te horen.
 * Opslaan en rekenen lezen de regel zoals hij is. Het basisdeegveld toont het blok zonder deze
 * regels en stuurt dat getal als `basisdeeg`; de server maakt precies het basisdeeg dat gewicht
 * (pas_toe/variant.py, zet_basisdeeg; koude blik 11 dec 2026, H1).
 */
function variantExtraRij(card, ing) {
    return !!card && card.type === CARD_TYPES.HOOFDDEEG && !!card._basisChain
        && !!ing && !ing.inherited;
}

/** Een eigen losse regel van een variant: hoort in het blok "Extra voor dit brood" (pure functie). */
function variantLosseExtra(card, ing) {
    return variantExtraRij(card, ing) && !ing.childRef;
}

/** Het aantal regels van een kaart zoals de bakker ze ziet: zonder de lege invulregel. */
function aantalRegels(card) {
    var n = 0;
    var rijen = (card && card.ingredients) || [];
    for (var i = 0; i < rijen.length; i++) {
        if (variantExtraRij(card, rijen[i])) continue;
        if (rijen[i].childRef || (rijen[i].name && String(rijen[i].name).trim())) n++;
    }
    return n;
}

function _standaard(s) { return s.eenheidStandaard ? s.eenheidStandaard() : ''; }
// Zonder weergave.js (losse tests): het recept zelf.
function _gelijk(s) { return !s._weergaveGelijk || s._weergaveGelijk(); }
/**
 * De eenheid van een regel: de keuze van de bakker (eenheid.js), anders automatisch. Automatisch
 * kijkt naar het gewicht bij 1x, ook als het scherm N keer het recept toont: de eenheid verandert
 * alleen als de bakker op g/kg klikt, nooit vanzelf doordat N het getal groter maakt (klikproef
 * 9 dec 2026, de productowner "3a": zout 10,9 werd op 37x 10,9 kg). Zonder eenheid.js (losse tests, andere
 * schermen) en bij 1x: automatisch op het getoonde gewicht, zoals vroeger.
 */
function _keuze(s, ing) { return s.eenheidVanRij ? s.eenheidVanRij(ing) : ''; }
function _rij(s, ing) {
    var keuze = _keuze(s, ing);
    if (keuze || _gelijk(s) || !ing) return keuze;
    return gewichtEenheid(ing.amount_grams);
}
function _toon(s, ing) { return s.toonGram ? s.toonGram(ing) : (ing ? ing.amount_grams : null); }

var gewichtveldMixin = {
    aantalRegels: aantalRegels,
    variantExtraRij: variantExtraRij,
    variantLosseExtra: variantLosseExtra,

    // Het veld toont het getal, de eenheid staat ernaast. Bij N keer het recept komt elk getoond
    // gewicht van de server (weergave.js, toonGram/toonRij); het scherm rekent het niet zelf
    // (klikproef 9 dec 2026, hoog a en b; besluit 9 dec: Nx is N keer het recept).
    // De eenheid komt uit de keuze van de bakker (eenheid.js): per regel, anders die van het
    // recept, anders automatisch (vanaf 1000 g in kg).
    gramValue: function (ing) {
        return getalIn(_toon(this, ing), _rij(this, ing));
    },
    /** *gram* zoals het er al getoond staat (een totaal van toonBlokTotaal). */
    gewichtEenheidVan: function (gram) {
        return eenheidIn(gram, _standaard(this));
    },
    rowEenheid: function (card, ing) {
        return eenheidIn(this.toonRij(card, ing), _rij(this, ing));
    },
    /** Een regel zoals de tabel hem toont: het recept, of bij Nx de server. */
    toonRij: function (card, ing) {
        return _gelijk(this) ? this.rowGrams(card, ing) : _toon(this, ing);
    },
    /** Het totaal van een blok zoals de tabel het toont: de som van de getoonde regels. */
    toonBlokTotaal: function (card) {
        return this.blokTotaalGram(card, !_gelijk(this));
    },
    /** Het gewicht van de koppelregel van een subrecept-kaart, of het kaarttotaal. */
    koppelGram: function (card) {
        var rij = this._koppelRijVan ? this._koppelRijVan(card) : null;
        var gram = rij ? parseFloat(rij.amount_grams) : NaN;
        // Zonder koppelregel (het hoofddeeg zelf): het totaal zoals het blok het toont.
        return isNaN(gram) ? this.blokTotaalGram(card) : gram;
    },
    sectieEenheid: function (card) {
        // Een subrecept: zijn koppelregel (koppelGram), anders het blok; zoals de tabel het toont.
        var rij = isSubSection(card) && this._koppelRijVan ? this._koppelRijVan(card) : null;
        var gram;
        if (!isSubSection(card)) gram = this.sectionTotalGram(card, !_gelijk(this));
        else if (rij && !isNaN(parseFloat(rij.amount_grams))) return eenheidIn(_toon(this, rij), _rij(this, rij));
        else gram = this.toonBlokTotaal(card);
        return eenheidIn(gram, _standaard(this));
    },
    rowGramsDisplay: function (card, ing) {
        // Kaal getal; de eenheid staat in de kolom-span ernaast (rowEenheid).
        var grams = this.toonRij(card, ing);
        return grams != null ? getalIn(grams, _rij(this, ing)) : '-';
    },
    sectionTotal: function (card) {
        var gram = this.toonBlokTotaal(card);
        return gram == null ? '' : getalIn(gram, _standaard(this));
    },
    /**
     * Het totaal zoals het blok het toont: zonder de eigen extra's van een variant in de kaart
     * van het basisdeeg (variantExtraRij). Rekenen (gevolg, kop) houdt sectionTotalGram, het hele
     * deeg. *getoond*: de regels zoals de tabel ze bij Nx toont (toonRij).
     */
    blokTotaalGram: function (card, getoond) {
        var gram = this.sectionTotalGram(card, getoond);
        if (gram == null || !card || !card._basisChain) return gram;
        for (var i = 0; i < card.ingredients.length; i++) {
            if (!variantExtraRij(card, card.ingredients[i])) continue;
            var extra = getoond ? _toon(this, card.ingredients[i]) : this.rowGrams(card, card.ingredients[i]);
            if (extra != null) gram -= extra;
        }
        return gram;
    },
    sectionTotalGram: function (card, getoond) {
        // Een leeg subrecept weegt wat de koppeling zegt (Ruben, 5 dec 2026: Kaneelvulling met
        // 1842 g in de proef toonde 0 g, de som van zijn lege invulregel).
        if (leegSubrecept(card) && this._koppelRijVan) {
            var rij = this._koppelRijVan(card);
            var koppel = rij ? parseFloat(getoond ? _toon(this, rij) : rij.amount_grams) : NaN;
            if (!isNaN(koppel) && koppel > 0) return koppel;
        }
        var total = 0;
        var seen = false;
        for (var i = 0; i < card.ingredients.length; i++) {
            var grams = getoond ? _toon(this, card.ingredients[i]) : this.rowGrams(card, card.ingredients[i]);
            if (grams != null) {
                total += grams;
                seen = true;
            }
        }
        return seen ? total : null;
    },
    /**
     * Wat de bakker in een gewichtsveld typte, als grammen (tekst voor de rekenlaag); null als
     * het geen gewicht is (dan blijft het oude staan, het vak zet de aanroeper terug).
     * *huidig*: het gewicht dat er stond; dat bepaalt de eenheid. Leest het scherm het getal
     * in de andere eenheid (1050 in een kiloveld = 1050 g), dan meldt het dat: "1050 gelezen als 1050 g".
     * Staat de weergave op 10x, dan typte de bakker het gewicht voor tien: het gaat zo naar de
     * server, die het door tien deelt (getypt.js, `keer`). Past het gewicht niet in de lijst
     * getypte wijzigingen (de terugval), dan kan het alleen bij 1x: melden, het oude blijft staan.
     * *card*: de kaart van de regel, of bij een koppel (zonder *ing*) de kaart van het subrecept.
     */
    gewichtInvoer: function (waarde, huidig, ing, card) {
        var plek = ing || (card && this._koppelRijVan ? this._koppelRijVan(card) : null);
        var getoond = plek ? _toon(this, plek) : huidig;
        if (!_gelijk(this) && this._lijstGewichtKan && !this._lijstGewichtKan(card, ing)) {
            if (window.showToast) window.showToast('error', gettext('Dit gewicht wijzig je bij 1x het recept.'));
            return null;
        }
        // Zonder keuze raadt het inlezen nog steeds (1050 in een kiloveld = 1050 g), in de eenheid
        // waarin het veld staat.
        var keuze = plek ? _keuze(this, plek) : _standaard(this);
        var gelezen = leesGewicht(waarde, getoond, keuze, keuze ? '' : (plek ? _rij(this, plek) : ''));
        if (!gelezen) {
            // Leeg mag (de regel zonder gewicht). Tekst zonder getal ("suiker", "abc") is geen
            // gewicht: melden en het oude gewicht laten staan, nooit stil vervangen door de
            // standaard (proef als Ruben 6 dec 2026, M4: 1619 werd zonder melding 863).
            if (String(waarde == null ? '' : waarde).trim() === '') return waarde;
            if (window.showToast) {
                window.showToast('error', zin(gettext('"%(invoer)s" is geen gewicht; het gewicht blijft staan.'), {
                    invoer: String(waarde).trim(),
                }));
            }
            return null;
        }
        if (gelezen.gelezenAls && window.showToast) {
            window.showToast('info', zin(gettext('%(getal)s gelezen als %(gewicht)s'), {
                getal: String(waarde).trim(), gewicht: String(waarde).trim() + ' ' + gelezen.gelezenAls,
            }));
        }
        // Op 0,0001 g, zonder de ruis van een kilo maal duizend.
        return String(parseFloat(gelezen.gram.toFixed(4)));
    },
};

export { aantalRegels, gewichtveldMixin, leegSubrecept, variantExtraRij, variantLosseExtra };
