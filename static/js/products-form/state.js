// @ts-check
/**
 * Initial reactive state for the productForm Alpine component.
 *
 * Behaviour lives in sibling mixin modules. Moved from inline state in
 * static/js/products-form.js as part of PLAN_FRONTEND_GODFILES COMMIT_17.
 *
 * Deze file is de blueprint voor JSDoc-typing volgens DESIGN_SYSTEM
 * sectie 21.6 - andere mixin-files krijgen `// @ts-nocheck` totdat ze
 * vergelijkbare type-coverage hebben.
 *
 * Safari 14+ compatible.
 */

import { gettext, zin, weekdagKort, weekdagLang } from './taal.js';

/**
 * @typedef {Object} Product
 * @property {string} name
 * @property {string} sku
 * @property {string} description
 * @property {string} short_description
 * @property {boolean} is_active
 * @property {boolean} is_featured
 * @property {string} ingredients_text
 * @property {string[]} allergens
 * @property {number|null} weight_grams
 * @property {number|null} brievenbus_per_pakje
 * @property {boolean} retourneerbaar
 * @property {boolean} baking_reminder_enabled
 * @property {string} tip
 * @property {string} herkomst
 * @property {number|string|null} supplier
 * @property {number|string|null} productie_soort
 * @property {number} gang
 * @property {string} gebruik
 * @property {string} waarom_de_bakker
 * @property {{sleutel: string, waarde: string}[]} kenmerken
 * @property {{vraag: string, antwoord: string}[]} vragen
 * @property {string[]} producten_in_recept
 * @property {boolean} biologisch
 * @property {string} bio_landbouw
 * @property {string} meer_info_url
 * @property {string} weight_display
 * @property {string[]} tags
 * @property {number[]} category_ids
 * @property {number|null} recipe
 * @property {string|null} recipe_name
 * @property {string|null} recipe_synced_at
 * @property {string[]} declaratie_mist  allergeencodes die een eigen tekst mogelijk niet noemt (alleen lezen)
 * @property {number} vat_category
 * @property {number|null} parent
 * @property {string} variant_name
 * @property {string} available_from
 * @property {string} available_until
 * @property {number[]} available_days
 * @property {number|null} daily_capacity
 * @property {number} low_stock_threshold
 * @property {number|null} weekly_capacity
 * @property {boolean} hide_outside_availability
 * @property {boolean} hide_when_sold_out
 * @property {boolean} hide_from_webshop
 * @property {{id?:number, start_date:string, end_date:string, capacity:number|null}[]} period_limits
 * @property {boolean} exclude_from_production
 * @property {boolean} is_boeking
 * @property {boolean} is_digitaal
 * @property {string} download_bestand
 * @property {boolean} allows_custom_text
 * @property {number|null} custom_text_fee
 * @property {number|null} custom_text_max_chars
 * @property {number|null} energy_kj
 * @property {number|null} fat
 * @property {number|null} saturated_fat
 * @property {number|null} carbohydrates
 * @property {number|null} sugars
 * @property {number|null} protein
 * @property {number|null} salt
 */

/**
 * Veldnaam -> mensentaal-label voor de foutsamenvatting bovenaan het
 * formulier. Onbekende veldnamen vallen terug op de ruwe naam (geen
 * stille drop) - zie de errorList-getter.
 */
const PRODUCT_FIELD_LABELS = {
    name: gettext('Naam'),
    sku: gettext('SKU'),
    short_description: gettext('Korte beschrijving'),
    description: gettext('Beschrijving'),
    meer_info_url: gettext('Link naar meer info'),
    allergens: gettext('Allergenen'),
    weight_grams: gettext('Gewicht'),
    vat_category: gettext('BTW-categorie'),
    low_stock_threshold: gettext("Drempel 'bijna op'"),
    min_order_cutoff_days: gettext('Besteltijd-ondergrens'),
    custom_text_fee: gettext('Meerprijs tekst'),
    custom_text_max_chars: gettext('Max. tekens tekst'),
    daily_capacity: gettext('Max. per dag'),
};

/**
 * Build the initial reactive state for the productForm Alpine component.
 *
 * @returns {{
 *   isNew: boolean,
 *   productId: number|null,
 *   categories: object[],
 *   priceCategories: object[],
 *   vatCategories: object[],
 *   allergens: object[],
 *   product: Product,
 *   availabilityMode: string,
 *   seasonDaysEnabled: boolean,
 *   hasDailyCapacity: boolean,
 *   hasWeeklyCapacity: boolean,
 *   isRecipeStale: boolean,
 *   prices: object[],
 *   variants: object[],
 *   showVariantAdd: boolean,
 *   newVariant: { variant_name: string, sku: string },
 *   options: object[],
 *   showOptionAdd: boolean,
 *   newOption: { name: string, price_adjustment: string },
 *   imagePreview: string|null,
 *   imageBlob: Blob|null,
 *   imageRemoved: boolean,
 *   imageSecondaryPreview: string|null,
 *   imageSecondaryBlob: Blob|null,
 *   imageSecondaryRemoved: boolean,
 *   recipeQuery: string,
 *   recipeResults: object[],
 *   recipeSearching: boolean,
 *   _recipeTimeout: number|null,
 *   tagInput: string,
 *   allergenHints: object[],
 *   changelog: object[],
 *   changelogOpen: boolean,
 *   changelogLoaded: boolean,
 *   showSyncDialog: boolean,
 *   syncData: object,
 *   syncIngredients: boolean,
 *   syncAllergens: boolean,
 *   syncNutrition: boolean,
 *   syncGewicht: boolean,
 *   gewichtBijKoppelen: boolean,
 *   volgtReceptGeladen: boolean,
 *   stuksBijKoppelen: boolean,
 *   gewichtKeuzeAntwoord: string,
 *   gewichtKeuzeLive: object|null,
 *   gewichtKeuzeGekozen: string,
 *   syncRecipeId: number|null,
 *   showDuplicateDialog: boolean,
 *   duplicateName: string,
 *   duplicateCopyPrices: boolean,
 *   duplicateCopyCategories: boolean,
 *   duplicateCopyRecipe: boolean,
 *   duplicateZichtbaar: boolean,
 *   showAsNew: boolean,
 *   savedIsNewUntil: string|null,
 *   saving: boolean,
 *   errors: Object<string,string>,
 *   loaded: boolean,
 * }}
 */
function initialProductFormState() {
    return {
        // ── Configuration (from DOM) ──────────────────────────
        isNew: true,
        productId: null,
        categories: [],
        priceCategories: [],
        vatCategories: [],
        defaultVatCategory: 0,
        allergens: [],

        // ── Product state ──────────────────────────────────────
        product: {
            name: '',
            sku: '',
            description: '',
            short_description: '',
            is_active: true,
            is_featured: false,
            ingredients_text: '',
            allergens: [],
            weight_grams: null,
            weight_display: '',
            stuks_per_batch: null,
            recept_per_batch: null,
            volgt_recept: false,
            brievenbus_per_pakje: null,
            retourneerbaar: true,
            baking_reminder_enabled: true,
            tip: '',
            herkomst: '',
            supplier: '',
            productie_soort: '',
            gang: 1,
            gebruik: '',
            waarom_de_bakker: '',
            kenmerken: [],
            vragen: [],
            producten_in_recept: [],
            biologisch: false,
            bio_landbouw: '',
            meer_info_url: '',
            tags: [],
            category_ids: [],
            recipe: null,
            recipe_name: null,
            recipe_synced_at: null,
            declaratie_mist: [],
            massabalans_ingredient: null,
            massabalans_ingredient_naam: null,
            vat_category: 0,
            parent: null,
            variant_name: '',
            available_from: '',
            available_until: '',
            available_days: [],
            min_order_cutoff_days: null,
            daily_capacity: null,
            low_stock_threshold: 3,
            weekly_capacity: null,
            hide_outside_availability: false,
            hide_when_sold_out: false,
            hide_from_webshop: false,
            houd_voorraad: false,
            period_limits: [],
            exclude_from_production: false,
            is_boeking: false,
            is_digitaal: false,
            download_bestand: '',
            allows_custom_text: false,
            custom_text_fee: null,
            custom_text_max_chars: null,
            energy_kj: null,
            fat: null,
            saturated_fat: null,
            carbohydrates: null,
            sugars: null,
            protein: null,
            salt: null,
        },
        availabilityMode: 'always',
        seasonDaysEnabled: false,
        hasDailyCapacity: false,
        hasWeeklyCapacity: false,
        isRecipeStale: false,

        // ── Voorraad ───────────────────────────────────────────
        // voorraadActief = de bakkerij-brede schakelaar (tab Recepturen). Staat
        // die uit, dan tonen we het blok niet: een schuifje dat niets doet is
        // erger dan geen schuifje.
        voorraadActief: false,
        // Wat er volgens de server op de plank ligt (ijkpunt + inleg). Dit is het
        // invoerveld "Op voorraad".
        voorraadStand: null,
        // Wat daarvan nog vrij is, server-berekend. Mag negatief zijn: de balie
        // verkoopt door. Nooit client-side uitrekenen.
        voorraadBeschikbaar: null,
        voorraadTotaal: null,

        // Algemene besteltijd (tenant), gevuld vanuit form-config in init.
        tenantOrderCutoffDays: 1,
        tenantCutoffTime: '',

        // ── Prices ─────────────────────────────────────────────
        prices: [],

        // ── Variants ───────────────────────────────────────────
        variants: [],
        showVariantAdd: false,
        newVariant: { variant_name: '', sku: '' },
        // Variant-editor (COMMIT_5): welke variant in bewerk-modus + zijn prijsrijen.
        editingVariantId: null,
        editingVariant: {
            variant_name: '', sku: '', weight_grams: null, display_order: 0, is_active: true,
            houd_voorraad: false, voorraad_stand: null, voorraad_totaal: null, voorraad_beschikbaar: null
        },
        editingVariantBtwRate: 0,
        variantPriceRows: [],
        savingVariant: false,

        // ── Options ────────────────────────────────────────────
        options: [],
        showOptionAdd: false,
        newOption: { name: '', price_adjustment: '0,00' },
        // Optieprijzen-per-categorie editor (COMMIT_6): welke optie open staat +
        // zijn per-categorie prijsrijen (matrix uit de category-prices API).
        editingOptionId: null,
        optionPriceRows: [],
        savingOptionPrices: false,

        // ── Pdf van een digitaal product ──────────────────────
        downloadFile: null,

        // ── Image ──────────────────────────────────────────────
        imagePreview: null,
        imageBlob: null,
        // Verwijderd in het formulier: bij opslaan ook op de server wissen.
        imageRemoved: false,

        // ── Secondary image ──────────────────────────────────
        imageSecondaryPreview: null,
        imageSecondaryBlob: null,
        imageSecondaryRemoved: false,

        // ── Recipe search ──────────────────────────────────────
        recipeQuery: '',
        recipeResults: [],
        recipeSearching: false,
        _recipeTimeout: null,

        // ── Grondstof voor de massabalans (PLAN_MASSABALANS_DOORVERKOOP) ──
        grondstofQuery: '',
        grondstofResults: [],
        _grondstofTimeout: null,

        // ── Tags ───────────────────────────────────────────────
        tagInput: '',

        // ── Allergen hints ─────────────────────────────────────
        allergenHints: [],

        // ── Changelog ──────────────────────────────────────────
        changelog: [],
        changelogOpen: false,
        changelogLoaded: false,

        // ── Sync dialog ──────────────────────────────────────────
        showSyncDialog: false,
        syncData: { recipe_name: '', ingredients_text: '', allergens: [], allergen_labels: [], nutrition_per_100g: null, voorstel_gewicht: null, voorstel_afwegen: null },
        syncGewicht: false,
        gewichtBijKoppelen: false,
        // Volgde het product het recept bij het laden (server)? Ontkoppelen zet het formulier los;
        // opnieuw koppelen zet deze stand terug (klikproef 11 dec 2026, punt 11).
        volgtReceptGeladen: false,
        stuksBijKoppelen: false,
        gewichtKeuzeAntwoord: '',
        // De vraag tussen batch- en productgewicht zodra het verschil ontstaat (klikproef 10 dec).
        gewichtKeuzeLive: null,
        gewichtKeuzeGekozen: '',
        _gewichtKeuzeVolg: 0,
        _gewichtKeuzeBij: null,
        _gewichtKeuzeTimeout: null,
        _recipeZoekVolg: 0,
        syncIngredients: true,
        syncAllergens: true,
        syncNutrition: true,
        syncRecipeId: null,

        // ── Duplicate dialog ───────────────────────────────────
        showDuplicateDialog: false,
        duplicateName: '',
        duplicateCopyPrices: true,
        duplicateCopyCategories: true,
        duplicateCopyRecipe: false,
        duplicateZichtbaar: false,

        // ── Nieuw-vlag ───────────────────────────────────────────
        showAsNew: true,
        // Opgeslagen is_new_until van een bestaand, nog lopend product (anders null).
        savedIsNewUntil: null,

        // ── Form state ─────────────────────────────────────────
        saving: false,
        errors: {},
        loaded: false,

        // ── Computed getters ───────────────────────────────────
        // Native getters MOETEN hier blijven (zelfde reden als products-list/state.js):
        // Object.assign() leest via [[Get]] en zou getters tot reguliere values
        // transformeren. In state-factory-return blijven ze native.

        get btwRate() {
            if (!this.product.vat_category) return 0;
            for (var i = 0; i < this.vatCategories.length; i++) {
                if (this.vatCategories[i].id === this.product.vat_category) {
                    return this.vatCategories[i].rate;
                }
            }
            return 0;
        },

        // Effectieve besteltijd = max(algemeen, product-ondergrens). Ondergrens
        // verlengt, verkort nooit.
        get effectiveCutoffDays() {
            return Math.max(this.tenantOrderCutoffDays || 0, this.product.min_order_cutoff_days || 0);
        },

        // Concreet weekdag-voorbeeld bij de effectieve besteltijd. Maandag-anker,
        // dynamisch in dagen + cutoff-tijd. Besteltijd bepaalt de vroegste datum;
        // open/dicht-dagen zijn een aparte filter (niet hier).
        get cutoffPreviewText() {
            var d = this.effectiveCutoffDays;
            if (!d || d < 1) return '';
            var res = weekdagLang((1 + d) % 7);
            if (this.tenantCutoffTime) {
                var after = weekdagLang((2 + d) % 7);
                return zin(gettext('Besteld op maandag vóór %(tijd)s → vroegste datum %(dag)s. Ná %(tijd)s → %(daarna)s.'),
                    { tijd: this.tenantCutoffTime, dag: res, daarna: after });
            }
            return zin(gettext('Besteld op maandag → vroegste datum %(dag)s (%(aantal)s dagen later).'), { dag: res, aantal: d });
        },

        // Foutsamenvatting bovenaan: zet de errors-bag om naar een lijst
        // {field, label, message, isNonField}. DRF levert arrays (["..."]),
        // client-side soms een string - beide worden leesbare tekst.
        // Onbekende veldnaam -> ruwe naam als label (geen stille drop).
        get errorList() {
            var errs = this.errors || {};
            var out = [];
            for (var key in errs) {
                if (!Object.prototype.hasOwnProperty.call(errs, key)) continue;
                var v = errs[key];
                var msg = Array.isArray(v) ? v.join(' ') : (v == null ? '' : String(v));
                var isNonField = (key === 'non_field_errors' || key === 'detail');
                out.push({
                    field: key,
                    label: isNonField ? '' : (PRODUCT_FIELD_LABELS[key] || key),
                    message: msg,
                    isNonField: isNonField,
                });
            }
            return out;
        },

        // De telvorm "2 van 5 nog beschikbaar". Het totaal staat er bewust bij:
        // bij doorverkoop aan de balie moet "-2 van 5" leesbaar blijven.
        get voorraadStandSuffix() {
            if (this.voorraadBeschikbaar === null) return '';
            if (this.voorraadBeschikbaar < 0) {
                return zin(gettext('van %(totaal)s, meer verkocht dan er lag'), { totaal: this.voorraadTotaal });
            }
            return zin(gettext('van %(totaal)s nog beschikbaar'), { totaal: this.voorraadTotaal });
        },

        get voorraadStandClass() {
            if (this.voorraadBeschikbaar === null) return '';
            if (this.voorraadBeschikbaar <= 0) return 'is-out';
            if (this.voorraadBeschikbaar <= (this.product.low_stock_threshold || 3)) return 'is-low';
            return '';
        },

        // De limiet-schuifjes dragen een afgeleide: uitzetten wist het getal, zodat
        // een uitgezette limiet nooit stilletjes blijft gelden. Dat zat eerder in
        // een @change op het vinkje; een schuifje is een knop, dus het verhuist
        // hierheen in plaats van dat het in de template blijft rondslingeren.
        toggleDailyCapacity: function () {
            this.hasDailyCapacity = !this.hasDailyCapacity;
            if (!this.hasDailyCapacity) {
                this.product.daily_capacity = null;
            }
        },

        toggleWeeklyCapacity: function () {
            this.hasWeeklyCapacity = !this.hasWeeklyCapacity;
            if (!this.hasWeeklyCapacity) {
                this.product.weekly_capacity = null;
            }
        },

        // Aanzetten vult meteen een beginstand voor: de opt-in en het ijkpunt
        // horen bij elkaar. Een product met de vlag aan en zonder stand staat op
        // nul en verdwijnt stil uit de winkel.
        toggleVoorraad: function () {
            this.product.houd_voorraad = !this.product.houd_voorraad;
            if (this.product.houd_voorraad && this.voorraadStand == null) {
                this.voorraadStand = 0;
            }
        },

        get availabilityStatusText() {
            if (this.availabilityMode === 'always') {
                return gettext('Beschikbaar op alle bakdagen');
            }
            var parts = [];
            if (this.product.available_from || this.product.available_until) {
                var from = this.product.available_from || '...';
                var until = this.product.available_until || '...';
                parts.push(zin(gettext('%(van)s t/m %(tot)s'), { van: from, tot: until }));
            }
            if (this.product.available_days.length > 0) {
                var names = this.product.available_days.map(function (d) { return weekdagKort(d % 7); });
                parts.push(names.join(' + '));
            }
            return parts.join(' — ') || gettext('Geen beschikbaarheid ingesteld');
        },

        // Datum tot wanneer dit product als "nieuw" toont. Bestaand & nog lopend:
        // de opgeslagen datum; anders client-side vandaag+30 (wat opslaan zet).
        get newUntilLabel() {
            var iso = this.savedIsNewUntil || this._computeNewUntilIso();
            return this._formatDutchDate(iso);
        },
    };
}

export { initialProductFormState };
