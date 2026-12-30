/**
 * Shared mapping functions for API data to state objects.
 * Used by load.js and link.js.
 *
 * Safari 14+ compatible.
 */

import { createIngredient, nieuweSleutel } from './state.js';

/**
 * Map API ingredient data to a state ingredient object.
 *
 * `_saved` bewaart de RAUWE opgeslagen waarden van de regel. Het scherm bouwt geen eigen
 * opslag-payload meer (plan oude invoer weg, O8): opslaan stuurt de lijst getypte wijzigingen.
 *
 * @param {Object} ai - Ingredient from recipe detail API.
 * @param {number} idx - Display order.
 * @returns {Object}
 */
function mapApiIngredient(ai, idx) {
    return createIngredient({
        // Sleutel van de regel in de database: hiermee zet het rekenblad van de server
        // het getal bij de juiste regel (ADR-0027). Een nieuwe regel heeft er geen.
        regel_id: ai.regel_id != null ? ai.regel_id : null,
        ingredient_id: ai.ingredient_id,
        name: ai.name,
        percentage: ai.percentage,
        amount_grams: ai.amount_grams,
        is_flour: ai.is_flour,
        is_weekwater: ai.is_weekwater || false,
        category: ai.category || 'overig',
        allergens: ai.allergens || [],
        cost_per_kg: ai.cost_per_kg ? parseFloat(ai.cost_per_kg) : null,
        display_order: idx,
        _saved: {
            percentage: ai.percentage != null ? ai.percentage : null,
            amount_grams: ai.amount_grams != null ? ai.amount_grams : null,
        },
    });
}

/**
 * Map API preparation steps to state objects.
 *
 * Elke stap krijgt hier al zijn sleutel (_uid): Alpine rendert de stappen direct na het
 * laden, nog vóór _postLoadSetup. Zonder sleutel faalde x-for met "reading 'after'"
 * (proef als Ruben 6 dec 2026, L7). De kop (getypt.js kopVan) neemt _uid niet mee.
 *
 * @param {Array|undefined} steps
 * @returns {Array}
 */
function mapPrepSteps(steps) {
    if (!steps || !steps.length) return [];
    var result = [];
    for (var i = 0; i < steps.length; i++) {
        var s = steps[i];
        result.push({
            _uid: nieuweSleutel('step'),
            instruction: s.instruction,
            duration_minutes: s.duration_minutes,
            display_order: s.display_order || i,
            temperature: s.temperature,
        });
    }
    return result;
}

export { mapApiIngredient, mapPrepSteps };
