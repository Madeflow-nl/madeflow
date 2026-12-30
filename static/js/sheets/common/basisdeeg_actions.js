/**
 * In-place basisdeeg-acties voor de recept-sheet (PLAN_IMPORT_BASISDEEG_VARIANT C8).
 *
 * Twee acties op een BESTAAND recept, naast Dupliceren/Archiveren in de header:
 * - "Variant van bestaand deeg": zoek een bron-recept (hergebruikt de gedeelde
 *   autocomplete) en koppel het als basisdeeg via rest-gewicht-modus.
 * - "Ontkoppel basisdeeg": materialiseer de bron-ingredienten als eigen rijen.
 *
 * Geen reken-/structuurlogica hier: beide roepen alleen de C7-endpoints aan.
 * De buitendeur (serializer + service) weigert ongeldige koppelingen met een
 * nette 400; die melding tonen we als toast (geen stille mislukking).
 *
 * Debouncing gebeurt in de template via Alpine `@input.debounce.300ms`.
 *
 * Safari 14+ compatible.
 */

import { apiGet, apiPost } from '../shared/fetch.js';
import { toast, confirm } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';

var AUTOCOMPLETE_URL = '/recipes/api/autocomplete/';
var LINK_BASE = '/recipes/api/recipes/';  // + id + /link-basisdeeg/ of /ontkoppel-basisdeeg/
var MIN_QUERY_LENGTH = 2;
var RELOAD_DELAY_MS = 600;
/** Percentage als tekst met komma, zonder nullen achter de komma: "20.00" -> "20", "12.50" -> "12,5". */
function _pct(waarde) {
    var n = parseFloat(waarde);
    if (!isFinite(n)) return '';
    return String(Math.round(n * 100) / 100).replace('.', ',');
}

/**
 * De melding vóór koppelen aan een bestaand deeg (R13a; tekst uit het UI-anker, akkoord productowner
 * 8 dec, 1a): "Spelt wordt het basisdeeg. Je eigen meel (Tarwebloem) en de regels die het
 * basisdeeg al heeft (Water) gaan weg. Je extra's (Rozijnen 20 %) blijven, als % van het meel
 * van het basisdeeg." Een deel zonder namen valt weg; een eigen subrecept met meel telt bij de
 * regels die het basisdeeg al heeft, een regel zonder percentage krijgt de bestaande zin
 * "Vervallen: ...". '' als er niets weggaat of blijft (dan geen dialoog, zoals sinds R13a).
 *
 * @param {object} plan antwoord van link-basisdeeg met alleen_plan (basisdeeg_plan.als_json)
 * @param {string} deeg naam van het gekozen deeg
 * @returns {string}
 */
function koppelMelding(plan, deeg) {
    var p = plan || {};
    var meel = p.weg_meel || [];
    var regels = (p.weg_dubbel || []).concat(p.weg_subrecepten || []);
    var zonder = p.weg_zonder_pct || [];
    var extras = (p.blijft || []).map(function (b) { return b.naam + ' ' + _pct(b.percentage) + ' %'; });
    if (!meel.length && !regels.length && !zonder.length && !extras.length) return '';
    var delen = [zin(gettext('%(deeg)s wordt het basisdeeg.'), { deeg: deeg })];
    if (meel.length && regels.length) {
        delen.push(zin(gettext('Je eigen meel (%(meel)s) en de regels die het basisdeeg al heeft (%(regels)s) gaan weg.'), {
            meel: meel.join(', '), regels: regels.join(', '),
        }));
    } else if (meel.length) {
        delen.push(zin(gettext('Je eigen meel (%(meel)s) gaat weg.'), { meel: meel.join(', ') }));
    } else if (regels.length) {
        delen.push(zin(gettext('De regels die het basisdeeg al heeft (%(regels)s) gaan weg.'), { regels: regels.join(', ') }));
    }
    if (zonder.length) {
        delen.push(zin(
            gettext('Vervallen: %(namen)s. Het basisdeeg levert dit al, of de regel had geen percentage. Voeg wat je mist opnieuw toe.'),
            { namen: zonder.join(', ') }
        ));
    }
    if (extras.length) {
        delen.push(zin(gettext("Je extra's (%(extras)s) blijven, als % van het meel van het basisdeeg."), { extras: extras.join(', ') }));
    }
    return delen.join(' ');
}

var basisdeegActionsMixin = {
    // --- Reactive state voor de bron-zoeker-modal ---
    basisdeegModalOpen: false,
    basisdeegQuery: '',
    basisdeegResults: [],
    basisdeegSelected: null,
    basisdeegBusy: false,

    /**
     * Heeft dit recept een basisdeeg-koppeling? De hoofddeeg-kaart draagt
     * dan een `source` (gezet door load.js voor een wrapper); een gewoon
     * eigen hoofddeeg heeft dat niet.
     *
     * @returns {boolean}
     */
    hasBasisdeeg: function () {
        var hd = this.hoofddeegCard();
        return !!(hd && hd.source && hd.source.recipeName);
    },

    /** Naam van het gekoppelde bron-deeg (voor de bevestigingstekst). */
    basisdeegSourceName: function () {
        var hd = this.hoofddeegCard();
        return hd && hd.source ? hd.source.recipeName : '';
    },

    /**
     * "Variant maken" (besluit productowner 7 dec 2026): een nieuw recept met dit recept als basisdeeg.
     * De server maakt het ("<naam> variant") en het scherm opent het meteen om te wijzigen: de
     * naam en alleen de extra's (binnenkomst.js, ?variant=nieuw). Niet-opgeslagen wijzigingen
     * hier blijven buiten de variant; die eerst opslaan of stoppen.
     */
    maakVariant: async function () {
        if (!this.recipeId || this.basisdeegBusy) return;
        if (this.isDirty || this.prodDirty) {
            toast('info', gettext('Sla eerst je wijzigingen op of stop, dan maak je de variant.'));
            return;
        }
        this.basisdeegBusy = true;
        try {
            var result = await apiPost(LINK_BASE + this.recipeId + '/variant-maken/', {});
            if (result.ok && result.data && result.data.redirect_url) {
                window.location.href = result.data.redirect_url;
                return;
            }
            toast('error', (result.data && result.data.error) || gettext('Variant maken mislukt'));
        } catch (err) {
            toast('error', gettext('Variant maken mislukt'));
        }
        this.basisdeegBusy = false;
    },

    /** Open de bron-zoeker-modal (alleen zinvol zonder bestaand basisdeeg). */
    openVariantDialog: function () {
        if (!this.recipeId || this.hasBasisdeeg()) return;
        this.basisdeegQuery = '';
        this.basisdeegResults = [];
        this.basisdeegSelected = null;
        this.basisdeegModalOpen = true;
    },

    /** Sluit de bron-zoeker-modal. */
    closeVariantDialog: function () {
        this.basisdeegModalOpen = false;
        this.basisdeegResults = [];
        this.basisdeegSelected = null;
    },

    /** Markeer een zoekresultaat als gekozen bron-deeg (nog niet koppelen). */
    pickBasisSource: function (recipe) {
        if (!recipe || !recipe.id) return;
        this.basisdeegSelected = recipe;
    },

    /**
     * Zoek bestaande recepten als bron-deeg. Filtert ingredient-hits en het
     * recept zelf eruit, zodat alleen koppelbare recepten overblijven.
     *
     * @param {string} query
     * @returns {Promise<void>}
     */
    searchBasisSource: async function (query) {
        var q = (query || '').trim();
        this.basisdeegSelected = null;
        if (q.length < MIN_QUERY_LENGTH) {
            this.basisdeegResults = [];
            return;
        }
        var self = this;
        var data = await apiGet(AUTOCOMPLETE_URL + '?q=' + encodeURIComponent(q));
        if (!Array.isArray(data)) {
            this.basisdeegResults = [];
            return;
        }
        this.basisdeegResults = data.filter(function (r) {
            return r && r.type === 'recipe' && !r.is_new && r.id && r.id !== self.recipeId;
        });
    },

    /**
     * Koppel het gekozen bron-recept als basisdeeg. Eerst de melding vooraf van de server
     * (alleen_plan, R13a: dezelfde regel als de actie), dan bevestigen, dan koppelen.
     *
     * @param {{id: number, name: string}} recipe
     * @returns {Promise<void>}
     */
    selectBasisSource: async function (recipe) {
        if (!recipe || !recipe.id || this.basisdeegBusy) return;
        var self = this;
        var url = LINK_BASE + this.recipeId + '/link-basisdeeg/';
        this.basisdeegBusy = true;
        var plan = null;
        try {
            var res = await apiPost(url, { source_recipe_id: recipe.id, alleen_plan: true });
            if (!res.ok || !res.data || !res.data.plan) {
                toast('error', (res.data && res.data.error) || gettext('Koppelen mislukt'));
                return;
            }
            plan = res.data.plan;
        } catch (err) {
            toast('error', zin(gettext('Koppelen mislukt: %(fout)s'), { fout: err && err.message }));
            return;
        } finally {
            this.basisdeegBusy = false;
        }
        if (plan.fout) {
            toast('error', plan.fout);
            return;
        }
        var melding = koppelMelding(plan, plan.bron || recipe.name || gettext('het gekozen deeg'));
        if (!melding) {
            await this._koppelBasisSource(recipe);
            return;
        }
        // Bestaande dialoog (zoals Ontkoppelen): focus op Annuleren, knop Koppelen.
        confirm({
            title: gettext('Koppel aan bestaand deeg…'),
            desc: melding,
            confirmText: gettext('Koppelen'),
            onConfirm: function () { return self._koppelBasisSource(recipe); },
        });
    },

    /** Koppel na de bevestiging en herlaad de sheet zodat de nieuwe structuur zichtbaar wordt. */
    _koppelBasisSource: async function (recipe) {
        if (this.basisdeegBusy) return;
        this.basisdeegBusy = true;
        try {
            var url = LINK_BASE + this.recipeId + '/link-basisdeeg/';
            var result = await apiPost(url, { source_recipe_id: recipe.id, mode: 'rest_gewicht' });
            if (result.ok) {
                this.basisdeegModalOpen = false;
                toast('success', zin(gettext('Gekoppeld als variant van %(naam)s'), { naam: recipe.name || gettext('het gekozen deeg') }));
                setTimeout(function () { window.location.reload(); }, RELOAD_DELAY_MS);
            } else {
                var msg = (result.data && result.data.error) || gettext('Koppelen mislukt');
                toast('error', msg);
            }
        } catch (err) {
            toast('error', zin(gettext('Koppelen mislukt: %(fout)s'), { fout: err && err.message }));
        } finally {
            this.basisdeegBusy = false;
        }
    },

    /**
     * Ontkoppel het basisdeeg na bevestiging: de bron-ingredienten worden
     * eigen rijen (onomkeerbaar). Herlaadt de sheet bij succes.
     */
    ontkoppelBasisdeeg: function () {
        if (!this.recipeId || !this.hasBasisdeeg()) return;
        var self = this;
        var bron = this.basisdeegSourceName();
        confirm({
            title: gettext('Basisdeeg ontkoppelen?'),
            desc: zin(gettext('De ingredienten van "%(bron)s" worden als eigen regels in dit recept overgenomen. Het recept rekent daarna identiek door, maar is niet meer gekoppeld.'), { bron: bron }),
            confirmText: gettext('Ontkoppelen'),
            danger: true,
            onConfirm: async function () {
                if (self.basisdeegBusy) return;
                self.basisdeegBusy = true;
                try {
                    var url = LINK_BASE + self.recipeId + '/ontkoppel-basisdeeg/';
                    var result = await apiPost(url, {});
                    if (result.ok) {
                        toast('success', gettext('Basisdeeg ontkoppeld'));
                        setTimeout(function () { window.location.reload(); }, RELOAD_DELAY_MS);
                    } else {
                        var msg = (result.data && result.data.error) || gettext('Ontkoppelen mislukt');
                        toast('error', msg);
                    }
                } catch (err) {
                    toast('error', zin(gettext('Ontkoppelen mislukt: %(fout)s'), { fout: err && err.message }));
                } finally {
                    self.basisdeegBusy = false;
                }
            },
        });
    },
};

export { basisdeegActionsMixin, koppelMelding };
