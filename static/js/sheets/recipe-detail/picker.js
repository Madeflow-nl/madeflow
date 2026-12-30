/**
 * "+ Subrecept"-picker voor het recept-detail 1-scherm.
 *
 * Zoekt in bestaande recepten (bestaand search-endpoint) of maakt via het
 * bestaande create-endpoint een minimaal nieuw recept aan. Een keuze koppelt
 * het recept als voorbereiding-sectie en vraagt dan om het gewicht: opslaan
 * gebeurt pas daarna, met de gewone opslaanknop. Een koppeling zonder hoeveelheid
 * rekende met het hele subrecept (2 kg soaker in een stol van 851 g, testbakkerij
 * 26 nov 2026); de server weigert die nu ook.
 * Gebruikt het gekozen recept zelf een subrecept dat hier al staat, dan weigert de
 * kiezer: het scherm heeft één kaart per subrecept, en de eigen koppeling viel bij
 * opslaan weg (Sukerbole met Tarwe voordeeg in Stol).
 *
 * Safari 14+ compatible.
 */

import { apiGet, apiPost } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { createCard, createIngredient } from '../common/state.js';
import { CARD_TYPES, DEBOUNCE_MS } from '../shared/constants.js';
import { buildNestedCardsFromCompositions } from '../common/load.js';
import { mapApiIngredient } from '../common/mappers.js';

var SEARCH_URL = '/recipes/api/recipes/';  // ?q=
var CREATE_URL = '/recipes/api/recipes/create/';
var LOS_SLEUTEL = 'rd-los-subrecept-';

/** Onthoud (per recept, in deze browser) een nieuw subrecept dat nog niet opgeslagen is. */
function _losBewaren(recipeId, waarde) {
    try {
        if (waarde) window.localStorage.setItem(LOS_SLEUTEL + recipeId, JSON.stringify(waarde));
        else window.localStorage.removeItem(LOS_SLEUTEL + recipeId);
    } catch (err) { /* opslag geblokkeerd: dan vraagt het scherm het niet */ }
}

function _losLezen(recipeId) {
    try {
        return JSON.parse(window.localStorage.getItem(LOS_SLEUTEL + recipeId) || 'null');
    } catch (err) {
        return null;
    }
}

/**
 * Naam van het eerste subrecept dat het gekozen recept (detail-payload) zelf gebruikt
 * en dat al als kaart in dit scherm staat, of null.
 */
function overlapMetKaarten(detail, cards) {
    var hier = {};
    for (var i = 0; i < cards.length; i++) {
        if (cards[i].linked_recipe_id) hier[cards[i].linked_recipe_id] = cards[i].name || '';
    }
    var onder = [];
    var comps = (detail && detail.components) || [];
    for (var j = 0; j < comps.length; j++) onder.push(comps[j].child_recipe_id);
    var genest = (detail && detail.nested_compositions) || [];
    for (var k = 0; k < genest.length; k++) onder.push(genest[k].recipe_id);
    for (var n = 0; n < onder.length; n++) {
        if (onder[n] != null && Object.prototype.hasOwnProperty.call(hier, onder[n])) return hier[onder[n]];
    }
    return null;
}

/**
 * De subrecepten onder een net gekozen subrecept, in de vorm van ``nested_compositions`` van het
 * receptscherm (pure functie): zijn eigen componenten op diepte 1 (via zijn naam), en wat daar
 * weer onder zit een diepte dieper. Zo staat de hele boom er meteen, niet pas na opslaan
 * (klikronde productowner 8 dec 2026, punt 7).
 */
function genesteVanDetail(detail, receptId, naam) {
    var lijst = [];
    ((detail && detail.components) || []).forEach(function (c) {
        if (!c.child_recipe_id) return;
        lijst.push({
            recipe_id: c.child_recipe_id,
            recipe_name: c.child_recipe_name || '',
            parent_recipe_id: receptId,
            depth: 1,
            via: naam || null,
            prep_time_hours: c.prep_time_hours || null,
            ingredients: c.ingredients || [],
            percentage: c.percentage != null ? c.percentage : null,
        });
    });
    ((detail && detail.nested_compositions) || []).forEach(function (n) {
        lijst.push(Object.assign({}, n, { depth: (n.depth || 0) + 1 }));
    });
    return lijst;
}

/**
 * De kaarten die weg moeten als de bakker een subrecept uit dit recept haalt (pure functie): de
 * kaart zelf, de kaarten van zijn eigen subrecepten (childRef-regels erin) en de geneste kaarten
 * eronder (ouder_recept_id). Het subrecept zelf blijft bestaan; alleen de koppeling gaat weg.
 */
function kaartenVanSubrecept(cards, card) {
    var weg = {};
    var recepten = {};
    var rij = [card];
    while (rij.length) {
        var k = rij.shift();
        if (!k || weg[k.id]) continue;
        weg[k.id] = true;
        if (k.linked_recipe_id) recepten[k.linked_recipe_id] = true;
        (k.ingredients || []).forEach(function (r) {
            if (r.childRef && r.childRef.cardId) rij.push(cards.filter(function (c) { return c.id === r.childRef.cardId; })[0]);
        });
        cards.forEach(function (c) {
            if (c.isNested && !weg[c.id] && recepten[c.ouder_recept_id]) rij.push(c);
        });
    }
    return weg;
}

var pickerMixin = {
    openSubrecipePicker: function () {
        this.pickerOpen = true;
        this.pickerQuery = '';
        this.pickerResults = [];
        this.pickerNewName = '';
    },
    closeSubrecipePicker: function () {
        this.pickerOpen = false;
    },

    searchSubrecipes: function (query) {
        this.pickerQuery = query;
        var q = (query || '').trim();
        if (this._pickerTimeout) clearTimeout(this._pickerTimeout);
        if (q.length < 1) {
            this.pickerResults = [];
            return;
        }
        var self = this;
        this._pickerTimeout = setTimeout(async function () {
            var data = await apiGet(SEARCH_URL + '?q=' + encodeURIComponent(q));
            var linkedIds = {};
            for (var i = 0; i < self.cards.length; i++) {
                if (self.cards[i].linked_recipe_id) linkedIds[self.cards[i].linked_recipe_id] = true;
            }
            var results = [];
            if (Array.isArray(data)) {
                for (var j = 0; j < data.length; j++) {
                    var item = data[j];
                    if (!item || !item.id) continue;
                    if (item.id === self.recipeId) continue;  // niet aan zichzelf koppelen
                    if (linkedIds[item.id]) continue;         // al gekoppeld
                    results.push(item);
                }
            }
            self.pickerResults = results;
        }, DEBOUNCE_MS);
    },

    /** Koppel een bestaand recept als voorbereiding; het gewicht volgt, daarna opslaan. */
    chooseSubrecipe: async function (result) {
        if (!result || !result.id) return false;
        var hoofddeeg = this._hoofddeegCard();
        if (!hoofddeeg) return false;

        var detail = null;
        try {
            detail = await apiGet(SEARCH_URL + result.id + '/');
        } catch (err) {
            detail = null;
        }
        var dubbel = overlapMetKaarten(detail, this.cards);
        if (dubbel != null) {
            toast('error', zin(gettext('%(recept)s gebruikt zelf %(sub)s, dat al in dit recept zit. Koppel het niet twee keer.'), {
                recept: result.name || '', sub: dubbel,
            }));
            return false;
        }

        // Getypte wijzigingen (getypt.js, R9d): het koppel gaat bij zijn eerste gewicht als
        // `nieuw_koppel` mee; zonder gewicht bewaart opslaan niets, zoals de oude invoer.
        // Alleen echt leeg als de server dat ook zegt (geen regels, geen subrecepten).
        var leeg = !!result.leeg && !!detail && !(detail.ingredients || []).length && !(detail.components || []).length;
        // Een bestaand subrecept toont meteen zijn eigen regels (op slot, zie hieronder).
        var eigen = (!leeg && detail && detail.ingredients || []).map(function (r, i) { return mapApiIngredient(r, i); });
        var card = createCard({
            type: CARD_TYPES.VOORBEREIDING,
            name: result.name || '',
            display_order: 60,
            linked_recipe_id: result.id,
            is_linked: true,
            used_in_count: (result.used_in || 0) + 1,
            ingredients: leeg ? [createIngredient({ display_order: 0 })] : eigen,
            // Een bestaand subrecept is nog niet geladen: een regel erin zou bij opslaan zijn
            // inhoud vervangen, dus op slot tot opslaan. Een net aangemaakt, leeg subrecept heeft
            // niets te vervangen: meteen bewerkbaar, zodat de vulling in het subrecept zelf komt
            // en niet in het hoofddeeg (Ruben, 4 dec 2026).
            _nogNietGeladen: !leeg,
        });
        this.cards.push(card);
        // De subrecepten eronder meteen als geneste kaarten, net als na laden (load.js stap 6).
        if (!leeg) buildNestedCardsFromCompositions(card, genesteVanDetail(detail, result.id, result.name), this.cards);
        hoofddeeg.ingredients.push(createIngredient({
            name: result.name || '',
            childRef: { type: 'existing', recipeId: result.id, cardId: card.id },
            // Nog geen opgeslagen koppel: alleen een getypt gewicht gaat mee (`nieuw_koppel`, getypt.js).
            _nieuwKoppel: true,
        }));

        this.closeSubrecipePicker();
        this.isDirty = true;
        if (leeg && this._lijstKoppel) {
            // Een leeg subrecept weegt wat zijn regels wegen (besluit 2a, 10 dec 2026): het koppel
            // gaat meteen met 0 g in de lijst, zodat een regel erin nooit vóór zijn koppel staat
            // (bakkersproef hertest C, rood 1: `nieuwe_kindregel` zonder `nieuw_koppel` gaf 400).
            // Geen melding "vul het gewicht in": het gewicht volgt de regels.
            this._lijstKoppel(card, 0);
            return true;
        }
        toast('info', zin(gettext('Vul het gewicht van %(naam)s in en sla dan op.'), { naam: result.name || '' }));
        return true;
    },

    /** Maak een minimaal nieuw recept aan en koppel het meteen. */
    createSubrecipe: async function () {
        var name = (this.pickerNewName || '').trim();
        if (!name) {
            toast('error', gettext('Geef het nieuwe subrecept eerst een naam'));
            return;
        }
        try {
            var result = await apiPost(CREATE_URL, { name: name, input_mode: this.inputMode, leeg_subrecept: true });
            if (!result.ok || !result.data || !result.data.id) {
                var msg = (result.data && result.data.error) || gettext('Aanmaken mislukt');
                toast('error', msg);
                return;
            }
            if (this.recipeId) _losBewaren(this.recipeId, { id: result.data.id, naam: name });
            await this.chooseSubrecipe({ id: result.data.id, name: name, used_in: 0, leeg: true });
        } catch (err) {
            toast('error', zin(gettext('Aanmaken mislukt: %(fout)s'), { fout: err.message }));
        }
    },

    /**
     * Na elk laden: is hier eerder een nieuw subrecept aangemaakt dat niet is opgeslagen, vraag
     * dan wat ermee moet (koppelen, archiveren of laten staan). Opgeslagen = het staat gekoppeld.
     */
    _losSubreceptNaLaden: async function () {
        if (!this.recipeId) return;
        var los = _losLezen(this.recipeId);
        if (!los) return;
        for (var i = 0; i < this.cards.length; i++) {
            if (this.cards[i].linked_recipe_id === los.id) {
                _losBewaren(this.recipeId, null);
                return;
            }
        }
        var detail = null;
        try {
            detail = await apiGet(SEARCH_URL + los.id + '/');
        } catch (err) {
            detail = null;
        }
        if (!detail || !detail.id) {
            _losBewaren(this.recipeId, null);  // intussen weg of gearchiveerd
            return;
        }
        // Verwijderen alleen aanbieden zolang het recept leeg en ongebruikt is.
        var leeg = !(detail.ingredients || []).length && !(detail.components || []).length && !(detail.used_in || []).length;
        this.losSubrecept = { id: los.id, naam: detail.name || los.naam, leeg: leeg };
    },
    losSubreceptKoppelen: async function () {
        var los = this.losSubrecept;
        this.losSubrecept = null;
        _losBewaren(this.recipeId, null);
        if (los) await this.chooseSubrecipe({ id: los.id, name: los.naam, used_in: 0, leeg: los.leeg });
    },
    /** Definitief weg; de server weigert (409) zodra het recept inhoud of gebruik heeft. */
    losSubreceptVerwijderen: async function () {
        var los = this.losSubrecept;
        this.losSubrecept = null;
        _losBewaren(this.recipeId, null);
        if (!los) return;
        var result = await apiPost('/recipes/api/recipes/' + los.id + '/verwijder-leeg/', {});
        if (!result.ok) {
            toast('error', (result.data && result.data.error) || gettext('Verwijderen mislukt'));
            return;
        }
        toast('success', zin(gettext('“%(naam)s” verwijderd'), { naam: los.naam }));
    },
    losSubreceptLaten: function () {
        this.losSubrecept = null;
        _losBewaren(this.recipeId, null);
    },

    /**
     * Het kruisje op een subrecept (productowner 8 dec 2026, "net zoals in de kassa bij het artikel in het
     * mandje"): alleen een direct subrecept van het hoofddeeg, niet in de bekijkstand, niet het
     * basisdeeg en geen genest subrecept (dat hoort bij zijn eigen recept).
     */
    kanSubreceptWeg: function (card) {
        if (!card || card.type === CARD_TYPES.HOOFDDEEG || card.isNested || card._basisChain) return false;
        if (this.inLeesStand && this.inLeesStand()) return false;
        var hoofddeeg = this._hoofddeegCard();
        return !!hoofddeeg && hoofddeeg.ingredients.some(function (r) {
            return r.childRef && r.childRef.cardId === card.id;
        });
    },

    /** Haal het subrecept uit dit recept: koppelregel, kaart en alles eronder; opslaan bevestigt. */
    subreceptWeg: function (card) {
        if (!this.kanSubreceptWeg(card)) return;
        var weg = kaartenVanSubrecept(this.cards, card);
        // `verwijder_koppel` (getypt.js, O3b); de server rekent het recept zonder.
        this._lijstSubreceptWeg(card, weg);
    },
};

export { genesteVanDetail, kaartenVanSubrecept, overlapMetKaarten, pickerMixin };
