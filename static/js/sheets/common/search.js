/**
 * Ingredient-name autocomplete (gedeeld; consumer: recipe-detail).
 *
 * Fetches from /recipes/api/ingredients/, debounces at DEBOUNCE_MS,
 * and protects against stale responses via a race-condition counter.
 * Selecting a result writes the ingredient id + category + allergens +
 * cost onto the row, and is_flour is inferred from the category.
 *
 * Extracted from ingredients.js to keep that file under the 400-line
 * budget. Depends on ingredientsMixin for getCardById and
 * _ingredientIdx, which are merged into the same Alpine state.
 *
 * Safari 14+ compatible.
 */

import { apiGet } from '../shared/fetch.js';
import { DEBOUNCE_MS } from '../shared/constants.js';

// Combined endpoint: returns ingredients + recipes with a `type` field.
// See T6 in PLAN_WIZARD_SHEET_SPLIT.md for the filter pattern we use
// here to split results into two sections.
var COMBINED_SEARCH_URL = '/recipes/api/autocomplete/';

var searchMixin = {

    /**
     * Start an autocomplete search. Sets the active row (for template
     * dropdown targeting) and debounces the fetch.
     */
    searchIngredients: function (cardId, uid, query) {
        this.activeIngredientCardId = cardId;
        this.activeIngredientUid = uid;
        this.ingredientSearchQuery = query;

        var q = (query || '').trim();
        if (q.length < 1) {
            this.ingredientSearchResults = [];
            return;
        }

        if (this._ingSearchTimeout) clearTimeout(this._ingSearchTimeout);
        var self = this;
        this._ingSearchTimeout = setTimeout(function () {
            self._doIngredientSearch(q);
        }, DEBOUNCE_MS);
    },

    /**
     * Race-guarded fetch that separates ingredients and recipes.
     * The combined endpoint returns both types in one response; we
     * split them so the dropdown can render two sections.
     */
    _doIngredientSearch: async function (query) {
        var counter = (this._ingSearchCounter || 0) + 1;
        this._ingSearchCounter = counter;

        var data = await apiGet(COMBINED_SEARCH_URL + '?q=' + encodeURIComponent(query));
        if (counter !== this._ingSearchCounter) return;

        var ingredients = [];
        var recipes = [];
        if (Array.isArray(data)) {
            for (var i = 0; i < data.length; i++) {
                var item = data[i];
                if (!item || item.is_new) continue;
                if (item.type === 'recipe' && item.id) {
                    recipes.push(item);
                } else if (item.type === 'ingredient' && item.id) {
                    ingredients.push(item);
                }
            }
        }
        this.ingredientSearchResults = ingredients;
        this.ingredientSearchRecipes = recipes;
    },

    /** Populate a row from an autocomplete selection and focus amount. */
    selectIngredient: function (cardId, uid, result) {
        if (!result || !result.id) return;
        var card = this.getCardById(cardId);
        if (!card) return;
        var idx = this._ingredientIdx(card, uid);
        if (idx < 0) return;

        var ing = card.ingredients[idx];
        ing.ingredient_id = result.id;
        ing.name = result.name || '';
        ing.category = result.category || 'overig';
        ing.allergens = result.allergens || [];
        ing.cost_per_kg = result.cost_per_kg ? parseFloat(result.cost_per_kg) : null;
        ing.is_flour = result.category === 'bloem';
        ing.childRef = null;

        this.closeIngredientAutocomplete();

        this.$nextTick(function () {
            var row = document.querySelector(
                '[data-card-id="' + cardId + '"][data-ing-uid="' + uid + '"]'
            );
            if (row) {
                var amountInput = row.querySelector('.ing-amount-input');
                if (amountInput) amountInput.focus();
            }
        });
    },

    /** Close dropdown and reset active-row pointers. */
    closeIngredientAutocomplete: function () {
        this.ingredientSearchResults = [];
        this.ingredientSearchRecipes = [];
        this.ingredientSearchQuery = '';
        this.activeIngredientCardId = null;
        this.activeIngredientUid = null;
    },
};

export { searchMixin };
