/**
 * Load module for the recipe-sheet: fetch and populate Alpine state.
 *
 * Follows the wizard's buildCardsFromRecipeData flow:
 * 1. Metadata
 * 2. Empty hoofddeeg card
 * 3. Component routing (basisdeeg / is_main_dough / afwerking)
 * 4. Own ingredients into hoofddeeg
 * 5. Hoofddeeg preparation_steps
 * 6. Nested compositions with depth/via/childRef
 * 7. Percentage-fallback post-pass
 * 8. triggerCalculate
 *
 * Safari 14+ compatible.
 */

import { apiGet } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { gettext } from '../shared/taal.js';
import { CARD_TYPES } from '../shared/constants.js';
import { createCard, createIngredient } from './state.js';
import { mapApiIngredient, mapPrepSteps } from './mappers.js';

var DETAIL_URL = '/recipes/api/recipes/';  // + id + /

/**
 * Build nested-composition cards onder een root-kaart (just-loaded of
 * just-linked existing recept). Walkt `nestedCompositions` in
 * parent→child volgorde (server levert die volgorde), bouwt per entry
 * een nieuwe `voorbereiding`-kaart (of `afwerking` als de parent dat is),
 * en update/insert een `childRef`-rij op de parent-kaart. Inheritance
 * van `_basisChain` propagateert van parent naar nieuwe kaart.
 *
 * Mutates `cards` in place (push) en parent-card ingredients (childRef).
 *
 * @param {Object} rootCard - de just-toegevoegde kaart (linked_recipe_id).
 * @param {Array} nestedCompositions - detail.nested_compositions van API.
 * @param {Array} cards - wizard/sheet cards array (mutated).
 */
function buildNestedCardsFromCompositions(rootCard, nestedCompositions, cards) {
    if (!nestedCompositions || !nestedCompositions.length) return;

    var recipeIdToCardId = {};
    if (rootCard && rootCard.linked_recipe_id) {
        recipeIdToCardId[rootCard.linked_recipe_id] = rootCard.id;
    }
    for (var p = 0; p < cards.length; p++) {
        if (cards[p].linked_recipe_id) {
            recipeIdToCardId[cards[p].linked_recipe_id] = cards[p].id;
        }
    }

    for (var q = 0; q < nestedCompositions.length; q++) {
        var nc = nestedCompositions[q];

        var parentCardId = recipeIdToCardId[nc.parent_recipe_id];
        var parentCard = null;
        if (parentCardId) {
            for (var s = 0; s < cards.length; s++) {
                if (cards[s].id === parentCardId) {
                    parentCard = cards[s];
                    break;
                }
            }
        }

        if (!parentCard) {
            if (typeof console !== 'undefined' && console.warn) {
                console.warn(
                    '[buildNestedCardsFromCompositions] nested "' + nc.recipe_name
                    + '" heeft parent_recipe_id=' + nc.parent_recipe_id
                    + ' die niet in de kaarten-lijst zit — kaart overgeslagen.'
                );
            }
            continue;
        }

        var ncInBasisChain = !!parentCard._basisChain;

        var ncIngs = [];
        var ncIngList = nc.ingredients || [];
        for (var r = 0; r < ncIngList.length; r++) {
            var nIng = mapApiIngredient(ncIngList[r], r);
            if (ncInBasisChain) nIng.inherited = true;
            ncIngs.push(nIng);
        }
        if (ncIngs.length === 0) {
            ncIngs.push(createIngredient({ display_order: 0 }));
        }

        var ncCardType = (parentCard.type === CARD_TYPES.AFWERKING)
            ? CARD_TYPES.AFWERKING
            : CARD_TYPES.VOORBEREIDING;

        var ncOrder = parentCard.display_order - 1;

        var ncCardOpts = {
            type: ncCardType,
            name: nc.recipe_name || '',
            display_order: ncOrder,
            linked_recipe_id: nc.recipe_id,
            // Het recept waar dit subrecept in zit: het rekenblad (ADR-0027) vindt hiermee de
            // juiste plek als hetzelfde subrecept op twee plaatsen in de boom staat.
            ouder_recept_id: nc.parent_recipe_id,
            is_linked: true,
            via: nc.via || null,
            depth: nc.depth || 0,
            isNested: true,
            prep_time: nc.prep_time_hours || null,
            ingredients: ncIngs,
        };
        if (ncInBasisChain) ncCardOpts._basisChain = true;

        var ncCard = createCard(ncCardOpts);
        cards.push(ncCard);
        recipeIdToCardId[nc.recipe_id] = ncCard.id;

        // Gewicht en procent van de koppeling komen van het rekenblad (R9a); hier alleen het
        // opgeslagen percentage, het scherm leidt niets af uit het meel.
        var ncEffectivePct = nc.percentage != null ? parseFloat(nc.percentage) : null;

        var ncNameLower = (nc.recipe_name || '').toLowerCase();
        var foundIng = false;
        for (var v = 0; v < parentCard.ingredients.length; v++) {
            // Sla rijen over die al door een ander subrecept zijn geclaimd, zodat
            // twee gelijknamige subrecepten elkaars childRef-pointer niet overschrijven
            // (de diepste editor-wortel van de stille dubbele koppeling).
            if (parentCard.ingredients[v].childRef) continue;
            if ((parentCard.ingredients[v].name || '').toLowerCase() === ncNameLower) {
                parentCard.ingredients[v].childRef = {
                    type: 'existing',
                    recipeId: nc.recipe_id,
                    cardId: ncCard.id,
                };
                if (!parentCard.ingredients[v].percentage && ncEffectivePct) {
                    parentCard.ingredients[v].percentage = ncEffectivePct;
                }
                foundIng = true;
                break;
            }
        }
        if (!foundIng) {
            var newChildRefIng = createIngredient({
                name: nc.recipe_name,
                percentage: ncEffectivePct,
                amount_grams: null,
                is_flour: false,
                childRef: {
                    type: 'existing',
                    recipeId: nc.recipe_id,
                    cardId: ncCard.id,
                },
            });
            if (ncInBasisChain) newChildRefIng.inherited = true;
            parentCard.ingredients.push(newChildRefIng);
        }
    }
}

/**
 * Mixin object for loading recipes into the recipe-sheet.
 */
var loadMixin = {

    /**
     * Load an existing recipe into the sheet state.
     *
     * @param {number} recipeId
     */
    loadRecipe: async function (recipeId) {
        this.isLoading = true;
        // Receptversies (B8b): een open versie of proef laadt in zijn eigen stand.
        var versie = this.openVersieId ? '?versie=' + encodeURIComponent(this.openVersieId) : '';
        var detail = null;
        try {
            detail = await apiGet(DETAIL_URL + recipeId + '/' + versie);
        } catch (e) {
            // Netwerkfout of time-out: zelfde melding als een fout antwoord, anders
            // blijft de laadregel staan zonder uitleg.
            detail = null;
        }
        if (!detail) {
            toast('error', gettext('Recept kon niet geladen worden'));
            this.isLoading = false;
            this.geladen = true;
            this.recipeId = null;
            return;
        }

        // Rauwe detail-antwoord bewaren voor read-only consumers (zijpaneel-
        // kaarten recept-detail-scherm: allergenen/used_in/kostprijs); blijft
        // zo ook vers na een save+reload (de json_script op de pagina niet).
        this.lastDetail = detail;

        // --- STAP 1: Metadata ---
        this.recipeName = detail.name || '';
        this.categoryId = detail.category_id || null;
        // Geen stuksgewicht = leeg, geen invulwaarde 750 (bakkersregel 7, 6 dec 2026).
        this.finalWeight = detail.final_weight ? parseFloat(detail.final_weight) : null;
        // Alleen de echte recept-override in het veld; leeg = het recept volgt
        // de bakkerij-standaard (cascade), het veld toont die als placeholder.
        this.productionLoss = detail.production_loss != null ? parseFloat(detail.production_loss) : '';
        this.bakeLoss = detail.bake_loss != null ? parseFloat(detail.bake_loss) : '';
        this.inputMode = detail.input_mode || 'pct';
        // g of kg (recipe-detail/eenheid.js): zonder keuze automatisch.
        // Met de subrecepten (recipe-detail/eenheid.js, _laadEenheden): elk op zijn eigen recept.
        if (typeof this._laadEenheden === 'function') {
            this._laadEenheden(detail);
        } else if ('eenheden' in this) {
            var e = detail.eenheden || {};
            this.eenheden = { standaard: e.standaard || '', regels: Object.assign({}, e.regels || {}) };
        }
        // detail.default_quantity is populated by recipe_detail_api since
        // COMMIT_0; the sheet saves it back via production-update
        // (COMMIT_5) and the wizard reads it in edit-modus.
        if (detail.default_quantity != null) {
            this.quantity = parseInt(detail.default_quantity, 10) || this.quantity || 1;
        }
        // Voorraad (maak-artikel): opt-in per recept, opgeslagen via production-update.
        if (detail.houd_voorraad != null) this.houdVoorraad = !!detail.houd_voorraad;
        if (detail.uitgang) this.uitgang = detail.uitgang;
        // Batch-invoer (batch-opbrengst): stuurt de Productie-kaart-modus.
        this.batchInvoer = !!detail.batch_invoer;

        // --- STAP 2: Hoofddeeg-kaart (of basisdeeg als hoofddeeg) ---
        // Scan components for basisdeeg first. If found, it becomes
        // the mainCard so the baker sees one unified formula.
        var comps = detail.components || [];
        var basisComp = null;
        for (var bc = 0; bc < comps.length; bc++) {
            if (comps[bc].role === 'basisdeeg') {
                basisComp = comps[bc];
                break;
            }
        }

        var mainCard;
        if (basisComp) {
            // Basisdeeg becomes the hoofddeeg. Its ingredients are
            // the recipe's formula, marked as inherited (read-only).
            var basisIngs = [];
            var bIngList = basisComp.ingredients || [];
            for (var bi = 0; bi < bIngList.length; bi++) {
                var bIng = mapApiIngredient(bIngList[bi], bi);
                bIng.inherited = true;
                basisIngs.push(bIng);
            }

            mainCard = createCard({
                type: CARD_TYPES.HOOFDDEEG,
                name: 'Hoofddeeg',
                display_order: 100,
                linked_recipe_id: basisComp.child_recipe_id || null,
                is_linked: true,
                prep_time: basisComp.prep_time_hours || null,
                ingredients: basisIngs,
                preparation_steps: mapPrepSteps(basisComp.preparation_steps),
                source: {
                    recipeId: basisComp.child_recipe_id,
                    recipeName: basisComp.child_recipe_name,
                },
                // Tag this card as part of the basisdeeg chain so stap 6
                // can propagate inherited=true to nested descendants
                // (e.g. Zondag's internal voorbereidingen when editing
                // Cereal). Own components of this recipe (Cereal's
                // Soaker) stay editable.
                _basisChain: true,
            });
        } else {
            mainCard = createCard({
                type: CARD_TYPES.HOOFDDEEG,
                name: 'Hoofddeeg',
                display_order: 100,
                ingredients: [],
            });
        }
        var cards = [mainCard];

        // --- STAP 3: Component-routing ---
        for (var j = 0; j < comps.length; j++) {
            var comp = comps[j];

            // Skip basisdeeg - already handled as mainCard above.
            if (comp.role === 'basisdeeg') continue;

            // Map component ingredients.
            var compIngs = [];
            var cIngList = comp.ingredients || [];
            for (var k = 0; k < cIngList.length; k++) {
                compIngs.push(mapApiIngredient(cIngList[k], k));
            }
            if (compIngs.length === 0) {
                compIngs.push(createIngredient({ display_order: 0 }));
            }

            var prepSteps = mapPrepSteps(comp.preparation_steps);

            if (comp.is_main_dough_ingredient) {
                // --- Tak 2: Voorbereiding die in hoofddeeg verschijnt ---
                var prepCard = createCard({
                    type: CARD_TYPES.VOORBEREIDING,
                    name: comp.child_recipe_name || '',
                    display_order: 50 + j,
                    linked_recipe_id: comp.child_recipe_id || null,
                    is_linked: !!comp.child_recipe_id,
                    used_in_count: comp.used_in_count || 0,
                    prep_time: comp.prep_time_hours || null,
                    ingredients: compIngs,
                    preparation_steps: prepSteps,
                });
                cards.push(prepCard);

                // childRef-rij in hoofddeeg.
                // Het opgeslagen koppelgewicht tot het rekenblad er is; zonder gewicht leeg (het
                // gewicht van de tak komt van de server, R9a: het scherm telt niets op).
                var koppelGram = comp.amount_grams != null ? parseFloat(comp.amount_grams) : NaN;
                mainCard.ingredients.push(createIngredient({
                    name: comp.child_recipe_name,
                    percentage: comp.percentage != null ? parseFloat(comp.percentage) : null,
                    // Alleen een percentage en geen gewicht in de database: een echt
                    // %-koppel dat meeschaalt met de bloem. Heeft het koppel ook een
                    // gewicht, dan leidde de server het % af en is het gewicht de
                    // waarheid (koude blik 4: anders verdween amount_grams bij opslaan).
                    koppelIsPct: comp.percentage != null && comp.amount_grams == null,
                    // Het aandeel zoals het opgeslagen staat: een %-koppel dat de bakker niet
                    // aanraakt gaat zo terug, niet teruggerekend uit afgeronde schermgrammen.
                    koppelPctOpgeslagen: comp.percentage != null ? comp.percentage : null,
                    koppelGramOpgeslagen: !isNaN(koppelGram) && koppelGram > 0 ? koppelGram : null,
                    // Zoals het in de database stond: de save stuurt de vlag terug en laat
                    // een koppeling zonder hoeveelheid leeg zolang de bakker hem niet typte.
                    hoofddeegVlag: !!comp.is_main_dough_ingredient,
                    // De sleutel van een getypt koppel (R9b2, getypt.js).
                    koppel_id: comp.koppel_id != null ? comp.koppel_id : null,
                    koppelLeeg: comp.percentage == null && comp.amount_grams == null,
                    amount_grams: !isNaN(koppelGram) && koppelGram > 0 ? koppelGram : null,
                    is_flour: false,
                    childRef: {
                        type: 'existing',
                        recipeId: comp.child_recipe_id,
                        cardId: prepCard.id,
                    },
                }));

            } else {
                // --- Tak 3: Afwerking / overig ---
                var afwCardType = comp.role || CARD_TYPES.AFWERKING;
                var afwCard = createCard({
                    type: afwCardType,
                    name: comp.child_recipe_name || '',
                    display_order: 150 + j,
                    linked_recipe_id: comp.child_recipe_id || null,
                    is_linked: !!comp.child_recipe_id,
                    used_in_count: comp.used_in_count || 0,
                    prep_time: comp.prep_time_hours || null,
                    ingredients: compIngs,
                    preparation_steps: prepSteps,
                });
                cards.push(afwCard);

                // childRef-rij in hoofddeeg (isAfwerking).
                // Zelfde regel als tak 2: het opgeslagen koppelgewicht wint.
                var afwKoppel = comp.amount_grams != null ? parseFloat(comp.amount_grams) : NaN;
                mainCard.ingredients.push(createIngredient({
                    name: comp.child_recipe_name,
                    percentage: comp.percentage != null ? parseFloat(comp.percentage) : null,
                    // Alleen een percentage en geen gewicht in de database: een echt
                    // %-koppel dat meeschaalt met de bloem. Heeft het koppel ook een
                    // gewicht, dan leidde de server het % af en is het gewicht de
                    // waarheid (koude blik 4: anders verdween amount_grams bij opslaan).
                    koppelIsPct: comp.percentage != null && comp.amount_grams == null,
                    // Het aandeel zoals het opgeslagen staat: een %-koppel dat de bakker niet
                    // aanraakt gaat zo terug, niet teruggerekend uit afgeronde schermgrammen.
                    koppelPctOpgeslagen: comp.percentage != null ? comp.percentage : null,
                    koppelGramOpgeslagen: !isNaN(afwKoppel) && afwKoppel > 0 ? afwKoppel : null,
                    // Zoals het in de database stond: de save stuurt de vlag terug en laat
                    // een koppeling zonder hoeveelheid leeg zolang de bakker hem niet typte.
                    hoofddeegVlag: !!comp.is_main_dough_ingredient,
                    koppel_id: comp.koppel_id != null ? comp.koppel_id : null,
                    koppelLeeg: comp.percentage == null && comp.amount_grams == null,
                    amount_grams: !isNaN(afwKoppel) && afwKoppel > 0 ? afwKoppel : null,
                    is_flour: false,
                    isAfwerking: true,
                    childRef: {
                        type: 'existing',
                        recipeId: comp.child_recipe_id,
                        cardId: afwCard.id,
                    },
                }));
            }
        }

        // --- STAP 4: Eigen ingredienten toevoegen aan hoofddeeg ---
        var apiIngs = detail.ingredients || [];
        for (var i = 0; i < apiIngs.length; i++) {
            mainCard.ingredients.push(mapApiIngredient(apiIngs[i], mainCard.ingredients.length + i));
        }
        if (mainCard.ingredients.length === 0) {
            mainCard.ingredients.push(createIngredient({ display_order: 0 }));
        }

        // --- STAP 5: Hoofddeeg preparation_steps ---
        mainCard.preparation_steps = mapPrepSteps(detail.preparation_steps);

        // --- STAP 6: Nested compositions ---
        buildNestedCardsFromCompositions(mainCard, detail.nested_compositions || [], cards);

        // --- STAP 7: geen eigen percentages ---
        // Gram, % en koppelgewicht van elke regel komen van het rekenblad van de server
        // (rekenblad.js, R9a); het scherm leidt hier niets af uit het meel.

        // --- STAP 7.6: Sorteer ingredient-rijen per kaart ---
        // Baker's logische volgorde binnen een kaart:
        //   1. inherited rijen bovenaan (van de basis), eigen rijen onder
        //   2. per blok: niet-childRef eerst (eigen/gewone ingredienten),
        //      daarna childRef-rijen (geneste component-referenties)
        //   3. per blok: bloem-type eerst (de 100%-basis die de baker
        //      als eerste ziet staan)
        //   4. binnen alles gelijk: display_order ascending
        for (var sri = 0; sri < cards.length; sri++) {
            cards[sri].ingredients.sort(function (a, b) {
                var ai = a.inherited ? 0 : 1;
                var bi = b.inherited ? 0 : 1;
                if (ai !== bi) return ai - bi;
                var ac = a.childRef ? 1 : 0;
                var bc = b.childRef ? 1 : 0;
                if (ac !== bc) return ac - bc;
                var af = a.is_flour ? 0 : 1;
                var bf = b.is_flour ? 0 : 1;
                if (af !== bf) return af - bf;
                return (a.display_order || 0) - (b.display_order || 0);
            });
        }

        // --- STAP 8: Zet kaarten en cascade grammen ---
        this.cards = cards;

        // Geen eigen cascade meer: de grammen van elk subrecept komen van het rekenblad
        // (getoond = opgeslagen, bakkersregels 1 en 5, 6 dec 2026).

        this.isLoading = false;
        this.geladen = true;
        this.triggerCalculate();
    },
};

export { loadMixin, buildNestedCardsFromCompositions };
