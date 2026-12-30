/**
 * De receptcategorie kiezen op het receptscherm (bakkersproef 9 en 10 dec 2026: "geen categorie
 * te kiezen"). Alleen bestaande categorieën; aanmaken en beheren blijft in Instellingen
 * (/recipes/categorieen/). Gaat via hetzelfde endpoint als de receptenlijst
 * (POST /recipes/api/recipes/<id>/category/); de categorie hoort niet bij een versie of proef.
 *
 * Safari 14+ compatible.
 */

import { apiGet, apiPost } from '../shared/fetch.js';
import { toast } from '../shared/errors.js';
import { gettext } from '../shared/taal.js';

var categorieMixin = {
    /** De categorieën van de bakkerij, één keer per scherm (alleen een opgeslagen recept). */
    laadCategorieen: async function () {
        if (!this.recipeId || this.receptCategorieen) return;
        var lijst = await apiGet('/recipes/api/categories/');
        this.receptCategorieen = Array.isArray(lijst)
            ? lijst.map(function (c) { return { id: c.id, naam: c.name }; })
            : [];
    },

    /** De gekozen categorie als tekst voor de select ('' = geen). */
    categorieWaarde: function () {
        var d = this.lastDetail || {};
        return d.category_id ? String(d.category_id) : '';
    },

    /** Kies een categorie (*waarde*: id als tekst, '' = geen). */
    kiesCategorie: async function (waarde) {
        if (!this.recipeId || this.categorieBezig) return;
        var id = waarde ? parseInt(waarde, 10) : null;
        var d = this.lastDetail || {};
        if ((d.category_id || null) === id) return;
        this.categorieBezig = true;
        try {
            var r = await apiPost('/recipes/api/recipes/' + this.recipeId + '/category/', { category_id: id });
            if (r.ok && r.data) {
                d.category_id = id;
                d.category = r.data.category_name || null;
                // Het recept kreeg een nieuwe tijd: anders weigert de volgende opslag als verouderd.
                if (r.data.updated_at) d.updated_at = r.data.updated_at;
                this.lastDetail = Object.assign({}, d);
                toast('success', gettext('Categorie gewijzigd'));
            } else {
                toast('error', (r.data && r.data.error) || gettext('Categorie wijzigen mislukt'));
            }
        } finally {
            this.categorieBezig = false;
        }
    },
};

function categorieState(state) {
    state.receptCategorieen = null;
    state.categorieBezig = false;
}

export { categorieMixin, categorieState };
