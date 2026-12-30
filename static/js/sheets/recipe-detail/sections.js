/**
 * Pure sectie-helpers voor het recept-detail 1-scherm.
 *
 * Productie-volgorde (het v4-anker): voorbereidingen diepste-eerst,
 * dan hoofddeeg/basisdeeg, dan afwerking; tiebreak display_order.
 * Gekopieerd uit de sheet's sortedCards (de sheet verdwijnt in Fase 2,
 * dus kopie boven een gedeelde import uit te slopen code).
 *
 * Geen Alpine, geen DOM: los testbaar in de browser-unit-tests.
 * Safari 14+ compatible.
 */

import { CARD_TYPES } from '../shared/constants.js';

/** Bak-volgorde-rang van een kaart: 0 voorbereiding, 1 hoofddeeg/basisdeeg, 2 afwerking. */
function blockRank(card) {
    if (card.type === CARD_TYPES.VOORBEREIDING) return 0;
    if (card.type === CARD_TYPES.AFWERKING) return 2;
    return 1;  // hoofddeeg / basisdeeg / overig
}

/**
 * Kaarten in platte sectie-volgorde: voorbereidingen diepste eerst
 * (grandchild boven zijn parent), dan hoofddeeg, dan afwerking.
 *
 * @param {Array} cards - Alpine-kaarten uit common/load.js
 * @returns {Array} nieuwe, gesorteerde array (input onaangeraakt)
 */
function orderSections(cards) {
    return cards.slice().sort(function (a, b) {
        var ra = blockRank(a);
        var rb = blockRank(b);
        if (ra !== rb) return ra - rb;
        if (ra === 0) {  // voorbereidingen: diepste eerst
            var da = a.depth || 0;
            var db = b.depth || 0;
            if (da !== db) return db - da;
        }
        return (a.display_order || 0) - (b.display_order || 0);
    });
}

/** Subrecept-sectie: gekoppeld aan een eigen recept (gluur + "Open recept"). */
function isSubSection(card) {
    return !!card.linked_recipe_id;
}

/**
 * Afgeleide sectie: dieper genest dan een direct subrecept. De hoeveelheid
 * volgt uit het tussenliggende recept en is hier nooit bewerkbaar (grijs).
 */
function isDerivedSection(card) {
    return (card.depth || 0) > 0;
}

/** URL van het eigen scherm van een subrecept, of null voor eigen secties. */
function openRecipeUrl(card) {
    return card.linked_recipe_id ? '/recipes/' + card.linked_recipe_id + '/' : null;
}

/**
 * Staat er al iets in het recept? (pure functie) Een gekoppeld subrecept of een regel met een
 * gekozen ingrediënt, een koppeling of een getypte naam telt; een lege, nog niet ingevulde regel
 * niet. Voor de zin "Nog geen ingrediënten" op een nieuw recept: die bleef staan als er al
 * ingrediënten waren (sessie Film, 7 dec 2026, bevinding 15).
 */
function heeftIngredienten(cards) {
    var lijst = cards || [];
    for (var i = 0; i < lijst.length; i++) {
        var card = lijst[i];
        if (card.linked_recipe_id) return true;
        var rows = card.ingredients || [];
        for (var r = 0; r < rows.length; r++) {
            var row = rows[r];
            if (row.ingredient_id || row.childRef || String(row.name || '').trim()) return true;
        }
    }
    return false;
}

export { blockRank, orderSections, isSubSection, isDerivedSection, openRecipeUrl, heeftIngredienten };
