/**
 * Grammen zoals het receptscherm ze toont (commitplan recept_versies R6, besluit productowner 27 nov
 * 2026): onder 20 g één decimaal (zout 10,9 g, gist 2,4 g), daarboven hele grammen. Halven
 * naar boven, net als recipes/services/recept_versie_grammen.py (_op_scherm), zodat de
 * wijzigingenlijst en het scherm hetzelfde afronden.
 *
 * Alleen het receptscherm (shared/format.js met displayGrams is weg sinds R9e: niemand laadde
 * hem nog). Safari 14+ compatible.
 */

var GRENS = 20;

/** Getal (pure functie); null bij geen getal. */
function schermGram(grams) {
    if (grams == null) return null;
    var n = parseFloat(grams);
    if (isNaN(n)) return null;
    if (n === 0) return 0;
    var teken = n < 0 ? -1 : 1;
    var a = Math.abs(n);
    // + 1e-9: 10,85 is in binaire breuk 10,8499999...; halven gaan naar boven.
    var r = a < GRENS ? Math.floor(a * 10 + 0.5 + 1e-9) / 10 : Math.floor(a + 0.5 + 1e-9);
    return teken * r;
}

/** Als tekst met komma voor in een zin: 10.9 -> "10,9" (pure functie). */
function gramTekst(grams) {
    var g = schermGram(grams);
    return g == null ? '' : String(g).replace('.', ',');
}

/**
 * Getypt getal uit een veld (pure functie): komma en punt allebei als decimaalteken, zodat
 * "7,6" uit het scherm niet als 7 terugkomt. Geeft een string voor parseFloat.
 */
function leesGetal(waarde) {
    return String(waarde == null ? '' : waarde).trim().replace(',', '.');
}

/**
 * Een getal terug in een veld (pure functie): "2.5" -> "2,5", leeg blijft leeg. Het model houdt
 * de punt (leesGetal) voor de rekenaar en de server; alleen wat de bakker ziet krijgt de komma.
 */
function kommaVeld(waarde) {
    return waarde == null ? '' : String(waarde).replace('.', ',');
}

/**
 * Gewichten in kilo of gram (PLAN_RECEPT_BATCHGEWICHT, besluit productowner 4 dec 2026): een kuip van
 * 50 kg leest in kilo's, zout en gist blijven grammen. Vanaf 1000 g in kg met drie decimalen
 * (29,762 kg), daaronder zoals schermGram (595 g, 10,9 g).
 */
var KG_VANAF = 999.5;

function inKg(grams) {
    var n = parseFloat(grams);
    return !isNaN(n) && Math.abs(n) >= KG_VANAF;
}

/** Het getal zonder eenheid: "29,762" of "595" (pure functie); leeg zonder getal. */
function gewichtGetal(grams) {
    if (grams == null || isNaN(parseFloat(grams))) return '';
    return inKg(grams) ? (parseFloat(grams) / 1000).toFixed(3).replace('.', ',') : gramTekst(grams);
}

/** De eenheid die bij gewichtGetal hoort: "kg" of "g". */
function gewichtEenheid(grams) {
    return inKg(grams) ? 'kg' : 'g';
}

/** Getal met eenheid voor in een zin: "29,762 kg", "595 g". */
function gewichtTekst(grams) {
    var getal = gewichtGetal(grams);
    return getal === '' ? '' : getal + ' ' + gewichtEenheid(grams);
}

/**
 * Een getypt gewicht in grammen (pure functie). Zonder eenheid geldt de eenheid die er staat
 * (die van *huidig*); "2 kg" en "500 g" zijn uitdrukkelijk. Wordt het gewicht in de getoonde
 * eenheid meer dan tien keer zo groot of klein en in de andere eenheid niet, dan is de andere
 * bedoeld: zout van 1,100 kg waar de bakker 1050 typt is 1050 g, geen 1050 kg. `gelezenAls`
 * zegt dan welke eenheid is aangenomen, zodat het scherm het kan melden.
 * *toonEenheid*: zonder keuze de eenheid waarin het veld staat, als die niet uit *huidig* volgt
 * (bij N keer het recept staat een regel in de eenheid van 1x, gewichtveld.js); het raden blijft.
 * @returns {{gram: number, gelezenAls: (string|null)}|null}
 */
function leesGewicht(invoer, huidig, eenheid, toonEenheid) {
    var tekst = String(invoer == null ? '' : invoer).toLowerCase();
    var kaal = tekst.replace(/[^0-9,.\-]/g, '');
    if (tekst.indexOf('kg') >= 0) return metGram(leesDecimaal(kaal, false), 1000);
    if (/\d\s*g/.test(tekst)) return metGram(leesDecimaal(kaal, true), 1);
    // Een gekozen eenheid (g of kg, de productowner 6 dec 2026): het getal is in die eenheid, zonder raden.
    if (eenheid === 'kg' || eenheid === 'g') return metGram(leesDecimaal(kaal, eenheid === 'g'), eenheid === 'kg' ? 1000 : 1);
    var nu = parseFloat(huidig);
    var staatInKg = toonEenheid === 'kg' || toonEenheid === 'g' ? toonEenheid === 'kg' : inKg(nu);
    var getal = leesDecimaal(kaal, !staatInKg);
    if (isNaN(getal) || getal < 0) return null;
    var getoond = staatInKg ? getal * 1000 : getal;
    var andere = staatInKg ? getal : getal * 1000;
    var ver = function (g) { return !(g > 0) || !(nu > 0) ? 1 : Math.max(g / nu, nu / g); };
    if (nu > 0 && getal > 0 && ver(getoond) > 10 && ver(andere) <= 10) {
        return { gram: andere, gelezenAls: staatInKg ? 'g' : 'kg' };
    }
    return { gram: getoond, gelezenAls: null };
}

/**
 * Een getypt getal (pure functie). Komma en punt zijn allebei een decimaalteken; staan ze er
 * allebei, dan is de punt het duizendtal ("1.234,5"). In een grammenvak (*inGram*) is een punt met
 * drie cijfers erachter ook een duizendtal: "1.200" is 1200 g, in een kilovak 1,2 kg (productowner 6 dec
 * 2026, "1a"). NaN zonder getal.
 */
function leesDecimaal(tekst, inGram) {
    var t = String(tekst == null ? '' : tekst).replace(/\s/g, '');
    if (t.indexOf('.') >= 0 && t.indexOf(',') >= 0) t = t.replace(/\./g, '').replace(',', '.');
    else if (t.indexOf(',') >= 0) t = t.replace(',', '.');
    else if (inGram && /^\d{1,3}(\.\d{3})+$/.test(t)) t = t.replace(/\./g, '');
    return parseFloat(t);
}

function metGram(getal, maal) {
    if (isNaN(getal) || getal < 0) return null;
    return { gram: getal * maal, gelezenAls: null };
}

/**
 * Gram als kilo, zoals schermGram afrondt (pure functie): drie decimalen, en vier als anders de
 * tiende gram onder 20 g wegvalt (eindproef 9 dec 2026: zout 0,3 g werd "0,000 kg"; nu 0,0003 kg,
 * 8,4 g = 0,0084 kg).
 */
function kiloGetal(grams) {
    var g = schermGram(grams);
    var tiende = Math.abs(g) < GRENS && Math.round(Math.abs(g) * 10) % 10 !== 0;
    return (g / 1000).toFixed(tiende ? 4 : 3).replace('.', ',');
}

/** Het getal in een gekozen eenheid ('g', 'kg'; leeg = automatisch) (pure functie). */
function getalIn(grams, eenheid) {
    if (grams == null || isNaN(parseFloat(grams))) return '';
    if (eenheid === 'kg') return kiloGetal(grams);
    if (eenheid === 'g') return gramTekst(grams);
    return gewichtGetal(grams);
}

/** De eenheid die bij getalIn hoort (pure functie). */
function eenheidIn(grams, eenheid) {
    return eenheid === 'kg' || eenheid === 'g' ? eenheid : gewichtEenheid(grams);
}

/**
 * Een gewicht met eenheid in de eenheid van het recept (pure functie): 'g', 'kg', of '' voor
 * automatisch (vanaf 1000 g in kg). Zo zeggen kop en meel hetzelfde als het subtotaal.
 */
function gewichtTekstIn(grams, eenheid) {
    var getal = getalIn(grams, eenheid);
    return getal === '' ? '' : getal + ' ' + eenheidIn(grams, eenheid);
}

export { GRENS, eenheidIn, getalIn, gewichtTekstIn, leesDecimaal, gewichtEenheid, gewichtGetal, gewichtTekst, gramTekst, inKg, kommaVeld, leesGetal, leesGewicht, schermGram };
