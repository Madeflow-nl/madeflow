/**
 * Initial reactive state for the recipe-sheet Alpine component.
 *
 * This module defines the data shape. No behaviour - that lives in
 * index.js (mount) and future action modules (calc, io, ingredients).
 *
 * Safari 14+ compatible.
 */

import { CARD_TYPES, INPUT_MODES } from '../shared/constants.js';

/**
 * Unieke sleutel voor kaarten, regels en stappen (Alpine x-for :key).
 *
 * Vroeger tijd + willekeurig getal 0-9999: bij het laden ontstaan tientallen regels in
 * dezelfde milliseconde, en dan was een dubbele sleutel een kwestie van tijd (~4% per keer
 * laden bij 30 regels). Alpine faalt dan met "Cannot read properties of undefined (reading
 * 'after')" (26 nov 2026). Een oplopend volgnummer per pagina is altijd uniek.
 */
var _volgnummer = 0;
function nieuweSleutel(prefix) {
    _volgnummer += 1;
    return prefix + '-' + Date.now() + '-' + _volgnummer;
}

/**
 * Create a blank card object.
 *
 * @param {Partial<Card>} [overrides]
 * @returns {Card}
 */
function createCard(overrides) {
    var card = {
        id: nieuweSleutel('card'),
        type: CARD_TYPES.VOORBEREIDING,
        name: '',
        display_order: 0,
        prep_time: null,
        ingredients: [],
        preparation_steps: [],
        is_linked: false,
        linked_recipe_id: null,
        collapsed: false,
    };
    if (overrides) {
        var keys = Object.keys(overrides);
        for (var i = 0; i < keys.length; i++) {
            card[keys[i]] = overrides[keys[i]];
        }
    }
    return card;
}

/**
 * Create a blank ingredient row.
 *
 * @param {Partial<Ingredient>} [overrides]
 * @returns {Ingredient}
 */
function createIngredient(overrides) {
    var ing = {
        uid: nieuweSleutel('ing'),
        ingredient_id: null,
        name: '',
        percentage: null,
        amount_grams: null,
        is_flour: false,
        is_weekwater: false,
        // `inherited` is explicitly false by default so template bindings
        // like :disabled="ing.inherited" see a proper boolean from the
        // start. Without this, the property is undefined until a
        // load-flow sets it true, which in our Alpine setup caused
        // :disabled to end up on the DOM as disabled="disabled" anyway.
        // Load-flows (wrapper basis, basisdeeg-chain in common/load.js,
        // linkExistingRecipe in wizard/components.js) overrule by
        // setting inherited = true.
        inherited: false,
        display_order: 0,
        category: 'overig',
        allergens: [],
        cost_per_kg: null,
        childRef: null,
        // Rauwe opgeslagen waarden (mapApiIngredient) en of de bakker deze regel
        // zelf heeft aangeraakt. Samen zorgen ze dat opslaan alleen wegschrijft
        // wat er echt getypt is; de rest gaat terug zoals hij stond. Een nieuwe
        // regel heeft geen _saved en valt dus terug op wat er op het scherm staat.
        _saved: null,
        _touched: false,
    };
    if (overrides) {
        var keys = Object.keys(overrides);
        for (var i = 0; i < keys.length; i++) {
            ing[keys[i]] = overrides[keys[i]];
        }
    }
    return ing;
}

/**
 * Build the initial state for a recipe sheet.
 *
 * @param {Object} [defaults] - Server-provided defaults from the template.
 * @param {number} [defaults.recipeId]
 * @param {number} [defaults.defaultProductionLoss]
 * @param {number} [defaults.defaultBakeLoss]
 * @param {string} [defaults.defaultInputMode]
 * @returns {Object} Alpine-compatible reactive state.
 */
function initialState(defaults) {
    var d = defaults || {};
    return {
        // --- Identity ---
        recipeId: d.recipeId || null,
        recipeName: '',
        categoryId: null,

        // --- Input mode ---
        inputMode: d.defaultInputMode || INPUT_MODES.PERCENTAGE,

        // --- Cards (formula blocks) ---
        cards: [
            createCard({ type: CARD_TYPES.HOOFDDEEG, name: 'Hoofddeeg', display_order: 100, ingredients: [createIngredient({ display_order: 0 })] }),
        ],

        // --- Calculation settings ---
        // Geen stuksgewicht = leeg; nooit een invulwaarde (bakkersregel 7, 6 dec 2026).
        finalWeight: null,
        quantity: 1,
        // Batch-invoer (batch-opbrengst): de getypte grammen zijn 1 batch en
        // final_weight is afgeleid (server = enige schrijver); de UI toont een
        // read-only stuksgewicht dat live meerekent (calc.js-spiegel).
        batchInvoer: false,
        // Verlies-velden = alleen de RECEPT-OVERRIDE ('' = geen override, het
        // recept volgt de bakkerij-standaard via de cascade). De standaard
        // staat hieronder los, zodat calc/save de twee nooit verwarren en een
        // save geen onbedoelde override bevriest.
        productionLoss: '',
        bakeLoss: '',
        tenantProductionLoss: d.defaultProductionLoss || 0,
        tenantBakeLoss: d.defaultBakeLoss || 0,

        // --- Computed output (populated by calc in 3.3) ---
        calculationResult: null,
        isCalculating: false,

        // --- UI state ---
        toast: { visible: false, message: '', type: 'success' },
        isSaving: false,
        isLoading: false,
        // Eerste keer laden klaar (ook na een laadfout, en meteen bij een nieuw
        // recept). Begint op onwaar, zodat het scherm voor en tijdens het laden
        // een laadregel toont en geen leeg recept. Wordt daarna nooit meer onwaar:
        // herladen na opslaan laat de inhoud staan.
        geladen: false,
    };
}

/**
 * Effectief verlies-% voor de reken-paden: de recept-override als het veld
 * een getal bevat, anders de bakkerij-standaard - exact de cascade van
 * resolve_recipe_loss serverkant (recept -> tenant -> 0). Een expliciete 0
 * in het veld telt als override (bv. ongebakken product bij een bakkerij
 * met standaard-bakverlies).
 */
function effectiveLoss(raw, tenantDefault) {
    var n = parseFloat(raw);
    return isNaN(n) ? (parseFloat(tenantDefault) || 0) : n;
}

export { initialState, createCard, createIngredient, effectiveLoss, nieuweSleutel };
