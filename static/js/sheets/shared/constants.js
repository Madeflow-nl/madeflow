/**
 * Shared constants for recipe/ingredient sheets.
 *
 * Single source of truth for card types, role colours, labels, and
 * configuration values that were previously duplicated across
 * recipe-detail/*.js and recipe-list.js.
 *
 * Safari 14+ compatible.
 */

/** Card / component types used in recipe composition. */
var CARD_TYPES = {
    VOORBEREIDING: 'voorbereiding',
    HOOFDDEEG: 'hoofddeeg',
    AFWERKING: 'afwerking',
    BASISDEEG: 'basisdeeg',
};

/** Input modes for ingredient quantities. */
var INPUT_MODES = {
    PERCENTAGE: 'pct',
    GRAM: 'gram',
};

/** Hex colours per card role (matches CSS custom properties in sheet.html). */
var ROLE_COLORS = {
    voorbereiding: '#c8923c',
    hoofddeeg: '#8a7a3c',
    afwerking: '#4a8a99',
    basisdeeg: '#6e9450',
};

/** Dutch display labels per card role. */
var ROLE_LABELS = {
    voorbereiding: 'Voorbereiding',
    hoofddeeg: 'Hoofddeeg',
    afwerking: 'Afwerking',
    basisdeeg: 'Basisdeeg',
};

/** CSS variable name fragments per role (for dynamic theming). */
var ROLE_CSS_VARS = {
    voorbereiding: 'prep',
    hoofddeeg: 'main',
    afwerking: 'finish',
    basisdeeg: 'base',
};

/** EU allergen codes (regulation 1169/2011). */
var EU_ALLERGENS = [
    'gluten', 'crustaceans', 'eggs', 'fish', 'peanuts', 'soybeans',
    'milk', 'nuts', 'celery', 'mustard', 'sesame', 'sulphites',
    'lupin', 'molluscs',
];

/** Debounce delay for search/autocomplete inputs (ms). */
var DEBOUNCE_MS = 300;

/** Baker's percentage tolerance for flour base (0.5 = half percent). */
var FLOUR_TOLERANCE_PCT = 0.5;

/** Maximum nesting depth for recursive card/component loading. */
var MAX_NESTING_DEPTH = 5;

/** Display order boundaries for card sorting. */
var DISPLAY_ORDER = {
    VOORBEREIDING_MAX: 99,
    HOOFDDEEG: 100,
    AFWERKING_MIN: 101,
};

export {
    CARD_TYPES,
    INPUT_MODES,
    ROLE_COLORS,
    ROLE_LABELS,
    ROLE_CSS_VARS,
    EU_ALLERGENS,
    DEBOUNCE_MS,
    FLOUR_TOLERANCE_PCT,
    MAX_NESTING_DEPTH,
    DISPLAY_ORDER,
};
