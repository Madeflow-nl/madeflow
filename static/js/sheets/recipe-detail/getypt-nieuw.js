/**
 * Nieuwe regels in de lijst getypte wijzigingen (getypt.js): wat het scherm op het moment van
 * verzenden op een nieuwe regel toont, gaat mee (koude blik 7f7b4953d, H1 en M4). Pure functies.
 *
 * Safari 14+ compatible.
 */

/**
 * De lijst met op elke `nieuwe_regel`/`nieuwe_kindregel` het ingrediënt dat nu op het scherm staat
 * (pure functie; koude blik 7f7b4953d, H1). De bakker kan na het getal nog een ander ingrediënt
 * kiezen (Notenmix, 60 g, dan Pinda): de wijziging droeg het eerste ingrediënt, de server bewaarde
 * Notenmix terwijl het scherm Pinda toonde (en pinda ontbrak op het etiket). Heeft de regel nu geen
 * ingrediënt (de naam is veranderd, nog niets gekozen), dan blijven zijn wijzigingen buiten de
 * lijst en staat de naam in *zonder*.
 */
function nieuwMetIngredient(cards, lijst) {
    var nu = {};
    (cards || []).forEach(function (card) {
        (card.ingredients || []).forEach(function (ing) {
            if (ing && ing._nieuwSleutel && !ing.childRef) nu[ing._nieuwSleutel] = ing;
        });
    });
    var zonder = [];
    var weg = {};
    var uit = [];
    (lijst || []).forEach(function (w) {
        var ing = nu[w.sleutel];
        if (!ing || (w.veld !== 'nieuwe_regel' && w.veld !== 'nieuwe_kindregel')) return;
        if (!ing.ingredient_id) {
            weg[w.sleutel] = true;
            var naam = String(ing.name || '').trim() || '?';
            if (zonder.indexOf(naam) < 0) zonder.push(naam);
        }
    });
    (lijst || []).forEach(function (w) {
        if (weg[w.sleutel]) return;
        var ing = nu[w.sleutel];
        if (ing && (w.veld === 'nieuwe_regel' || w.veld === 'nieuwe_kindregel') && w.ingredient !== ing.ingredient_id) {
            w = Object.assign({}, w, { ingredient: ing.ingredient_id });
        }
        uit.push(w);
    });
    return { lijst: uit, zonder: zonder };
}

/**
 * Weekwater op een nieuwe regel (pure functie; koude blik 7f7b4953d, M4): de vlag staat op het
 * scherm, de wijziging komt pas als de regel er in de lijst is. Per nieuwe regel met weekwater aan
 * één `weekwater` achteraan, op de tijdelijke sleutel van zijn `nieuwe_regel`/`nieuwe_kindregel`.
 */
function weekwaterNieuw(cards, lijst) {
    var uit = [];
    (cards || []).forEach(function (card) {
        (card.ingredients || []).forEach(function (ing) {
            if (!ing || !ing.is_weekwater || !ing._nieuwSleutel) return;
            var nieuw = (lijst || []).filter(function (w) {
                return (w.veld === 'nieuwe_regel' || w.veld === 'nieuwe_kindregel') && w.sleutel === ing._nieuwSleutel;
            })[0];
            if (!nieuw) return;
            var w = { veld: 'weekwater', sleutel: ing._nieuwSleutel, waarde: 1, eenheid: '' };
            if (nieuw.kind != null) w.kind = nieuw.kind;
            uit.push(w);
        });
    });
    return uit;
}

/**
 * Staat er een getal op een nieuwe regel zonder ingrediënt (pure functie)? Dat getal kan niet mee
 * en viel bij opslaan stil weg (bakkersproef 10 dec 2026: 30 g op een lege regel).
 */
function getalZonderIngredient(cards) {
    return (cards || []).some(function (card) {
        return (card.ingredients || []).some(function (ing) {
            return !!ing && !!ing._wacht && !ing.ingredient_id && !ing.childRef && !ing.inherited;
        });
    });
}

/**
 * Alleen productievelden en nog geen regel of subrecept (pure functie): een leeg nieuw recept
 * waar de bakker per batch koos. Dan valt er niets te rekenen; de server zou "per batch vraagt
 * een batch" melden. Die melding hoort bij opslaan, niet bij de keuze (bakkersproef hertest
 * 10 dec 2026, oranje 11). *wijzigingen*: de lijst van het voorbeeld.
 */
var PRODUCTIEVELDEN = ['per_batch', 'batch', 'aantal', 'productieverlies', 'bakverlies'];
function alleenProductie(wijzigingen) {
    var lijst = wijzigingen || [];
    return lijst.length > 0 && lijst.every(function (w) { return PRODUCTIEVELDEN.indexOf(w.veld) >= 0; });
}

export { alleenProductie, getalZonderIngredient, nieuwMetIngredient, weekwaterNieuw };
