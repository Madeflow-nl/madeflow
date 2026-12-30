/**
 * Bewerk-laag voor het recept-detail 1-scherm: regels erbij, slepen, bereiding en de meel-hint.
 *
 * Het scherm rekent niet (plan oude invoer weg, O7): een getypt gewicht of percentage gaat als
 * wijziging naar de server (getypt.js) en het scherm toont het antwoord (rekenblad.js). Hier staat
 * alleen wat geen getal uitrekent: de %-kolom open of dicht (canUsePct), de meel-hint, een lege
 * regel erbij, slepen en de bereidingsstappen.
 *
 * Pure functies bovenaan (browser-unit-getest), Alpine-mixin eronder.
 * Safari 14+ compatible.
 */

import { createIngredient, nieuweSleutel } from '../common/state.js';

function _round2(value) {
    return Math.round(value * 100) / 100;
}

/** Meel-anker van een kaart: som grammen van eigen meel-rijen. */
function flourGramsOfCard(card) {
    var total = 0;
    for (var i = 0; i < card.ingredients.length; i++) {
        var ing = card.ingredients[i];
        if (ing.is_flour && !ing.childRef && !ing.inherited) {
            total += parseFloat(ing.amount_grams) || 0;
        }
    }
    return total;
}

/** Of de %-kolom bruikbaar is: alleen met een meel-anker > 0. */
function canUsePct(card) {
    return flourGramsOfCard(card) > 0;
}

/**
 * Een eigen regel met een gewicht en nog geen meel in gram (pure functie): dan kan er geen
 * percentage komen, en het scherm zegt waarom (bakkersproef hertest 10 dec 2026, oranje 3:
 * water 650 g zonder bloem gaf zonder uitleg geen %).
 */
function meelOntbreekt(card) {
    if (canUsePct(card)) return false;
    return (card.ingredients || []).some(function (ing) {
        return !ing.is_flour && !ing.childRef && !ing.inherited && (parseFloat(ing.amount_grams) || 0) > 0;
    });
}

/**
 * Meel-vangnet (voordeur-hint; de server blijft de waarheid via
 * _validate_flour_percentages): som van de meel-percentages ~ 100.
 * Null zonder bruikbaar anker.
 */
function meelCheck(card) {
    if (!canUsePct(card)) return null;
    var sum = 0;
    for (var i = 0; i < card.ingredients.length; i++) {
        var row = card.ingredients[i];
        if (row.is_flour && !row.childRef && !row.inherited) {
            sum += parseFloat(row.percentage) || 0;
        }
    }
    sum = _round2(sum);
    return { ok: Math.abs(sum - 100) < 0.5, sum: sum };
}

/** Nieuwe, lege bereidingsstap met een stabiele render-key. */
function createStep() {
    return {
        _uid: nieuweSleutel('step'),
        instruction: '',
        duration_minutes: null,
        temperature: null,
    };
}

/**
 * Een lege regel in de kaart (pure functie): nog geen naam, geen ingrediënt en geen
 * subrecept. "+ Ingrediënt" of Enter gaat daarheen in plaats van er een tweede lege regel
 * bij te zetten (proef als Ruben 6 dec 2026, L5).
 */
function legeRegel(card) {
    var rijen = (card && card.ingredients) || [];
    for (var i = 0; i < rijen.length; i++) {
        var r = rijen[i];
        if (r.inherited || r.childRef || r.ingredient_id) continue;
        if (!String(r.name || '').trim()) return r;
    }
    return null;
}

/**
 * Alpine-mixin: rij-acties + dirty-tracking. De component levert zelf
 * markDirty-neveneffecten (unsaved-dot, guards) via state.isDirty.
 */
var editingMixin = {
    // --- Bereidingsstappen (leven op de hoofddeeg-kaart; payload kan al) ---
    mainSteps: function () {
        var hoofddeeg = this._hoofddeegCard();
        return hoofddeeg ? hoofddeeg.preparation_steps || [] : [];
    },
    addStep: function () {
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return;
        if (!hoofddeeg.preparation_steps) hoofddeeg.preparation_steps = [];
        hoofddeeg.preparation_steps.push(createStep());
        this.markDirty();
    },
    removeStep: function (index) {
        var steps = this.mainSteps();
        if (index < 0 || index >= steps.length) return;
        steps.splice(index, 1);
        this.markDirty();
    },
    setStepField: function (step, field, value) {
        var parsed = parseInt(value, 10);
        step[field] = isNaN(parsed) ? null : parsed;
        this.markDirty();
    },
    dragStartStep: function (index) {
        this._dragStepIndex = index;
    },
    dropOnStep: function (index) {
        var from = this._dragStepIndex;
        this._dragStepIndex = null;
        if (from == null || from === index) return;
        var steps = this.mainSteps();
        var moved = steps.splice(from, 1)[0];
        steps.splice(index, 0, moved);
        this.markDirty();
    },

    // Naam en bereiding rekenen niet: in de lijst gaan ze als kop mee bij opslaan (getypt.js, O2b).
    markDirty: function () {
        if (this._lijstKop && this._lijstKop()) return;
        this.isDirty = true;
    },

    onNameInput: function (card, ing) {
        // Een nieuwe regel blijft in de lijst getypte wijzigingen (getypt.js, naamGewijzigd).
        this.naamGewijzigd(card, ing);
        this.searchIngredients(card.id, ing.uid, ing.name);
    },

    /** Zet de cursor in het naamveld van een regel (na "+ Ingrediënt" of Enter). */
    _focusNaam: function (card, ing) {
        this.$nextTick(function () {
            var rij = document.querySelector('[data-card-id="' + card.id + '"][data-ing-uid="' + ing.uid + '"]');
            var veld = rij && rij.querySelector('.rd-name__in');
            if (veld) veld.focus();
        });
    },

    /**
     * Vóór een nieuwe regel (L5, proef als Ruben 6 dec 2026): de keuzelijst van de vorige
     * regel sluit, en staat er al een lege regel, dan gaat de cursor daarheen (true).
     */
    _naarLegeRegel: function (card) {
        this.closeIngredientAutocomplete();
        var leeg = legeRegel(card);
        if (leeg) this._focusNaam(card, leeg);
        return !!leeg;
    },

    addRowAfter: function (card, ing) {
        var idx = card.ingredients.indexOf(ing);
        var row = createIngredient({});
        // Alleen de opmaak van de kolommen (_structuur.html): welke kolom de bakker hier typt.
        row.lastTyped = this.inputMode === 'pct' ? 'pct' : 'gram';
        if (idx < 0) {
            card.ingredients.push(row);
        } else {
            card.ingredients.splice(idx + 1, 0, row);
        }
        // Een lege regel is nog geen wijziging voor de lijst getypte wijzigingen (getypt.js).
        this.isDirty = true;
        this._focusNaam(card, row);
    },
    // --- Sleep-volgorde (display_order = array-volgorde in de payload) ---
    dragStartRow: function (card, index) {
        this._dragCardId = card.id;
        this._dragIndex = index;
    },
    dropOnRow: function (card, index) {
        if (this._dragCardId !== card.id || this._dragIndex == null) return;
        var from = this._dragIndex;
        this._dragIndex = null;
        this._dragCardId = null;
        if (from === index) return;
        // Een wijziging `volgorde` (getypt.js, O2b).
        this._lijstVolgorde(card, from, index);
    },
};

export {
    flourGramsOfCard,
    canUsePct,
    meelCheck,
    meelOntbreekt,
    editingMixin,
    legeRegel,
};
