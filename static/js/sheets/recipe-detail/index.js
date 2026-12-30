/**
 * Alpine.data mount voor het recept-detail 1-scherm (Fase 1).
 *
 * Read-only interactie (COMMIT_4): gluur-uitklap, collapse, live calc.
 * Bewerken (COMMIT_5): dual-column gram/pct op de hoofddeeg-sectie,
 * laatst-getypt-wint, autocomplete, opslaan via opslaan/ (R12b) met
 * unsaved-guard. Gekoppelde secties (voorbereiding/afwerking) blijven
 * read-only tot COMMIT_6 (child-save-pad).
 *
 * Data via de bestaande common-laag: loadRecipe (1 detail-API-call) en het
 * rekenblad van de server (rekenblad.js, ADR-0027; API-fout = toast, nooit
 * verzonnen getallen). Het scherm rekent zelf geen uitkomst.
 *
 * Safari 14+ compatible.
 */

import { initialState } from '../common/state.js';
import { loadMixin } from '../common/load.js';
import { CARD_TYPES } from '../shared/constants.js';
import { confirm } from '../shared/errors.js';
import { gettext, zin } from '../shared/taal.js';
import { gramTekst, kommaVeld } from './schermgram.js';
import { gewichtveldMixin } from './gewichtveld.js';
import { searchMixin } from '../common/search.js';
import { isDerivedSection, isSubSection, openRecipeUrl, orderSections } from './sections.js';
import { canUsePct, editingMixin, meelCheck, meelOntbreekt } from './editing.js';
import { childrenMixin, sectionEditMode } from './children.js';
import { pickerMixin } from './picker.js';
import { saveMixin } from './save.js';
import { batchkopMixin } from './batchkop.js';
import { maakMixin } from './maak.js';
import { weergaveMixin, weergaveState } from './weergave.js';
import { typuitlegMixin, typuitlegState } from './typuitleg.js';
import { aanvullenMixin, nieuwIngredientMixin } from './aanvullen.js';
import { eenheidMixin, eenheidState } from './eenheid.js';
import { printenMixin, printenState } from './printen.js';
import { variantslotMixin } from './variantslot.js';
import { actionsMixin } from './actions.js';
import { versieState, versiesMixin } from './versies.js';
import { binnenkomstMixin, binnenkomstState } from './binnenkomst.js';
import { kopMixin } from './kop.js';
import { overMixin } from './over.js';
import { categorieMixin, categorieState } from './categorie.js';
import { terugMixin, terugState } from './terug.js';
import { allergenenMetRegels, gevolgMixin } from './gevolg.js';
import { versieDatumMixin, versieDatumState } from './versie-datum.js';
import { versiePaneelMixin, versiePaneelState } from './versie-paneel.js';
import { versieVergelijkMixin, versieVergelijkState } from './versie-vergelijk.js';
import { basisdeegActionsMixin } from '../common/basisdeeg_actions.js';
import { rekenbladMixin } from './rekenblad.js';
import { getyptMixin, getyptState } from './getypt.js';

document.addEventListener('alpine:init', function () {
    Alpine.data('recipeDetail', function () {
        var configEl = document.getElementById('detail-config');
        var config = configEl ? JSON.parse(configEl.textContent) : {};

        var state = initialState({
            recipeId: config.recipe_id || null,
            defaultProductionLoss: config.default_production_loss || 0,
            defaultBakeLoss: config.default_bake_loss || 0,
            defaultInputMode: config.default_input_mode || 'pct',
        });

        // Blok "Wat maak je per keer" (maak.js): de producten van het laatste rekenblad.
        state.rekenbladProducten = [];
        // Batch en of er een gewicht is, uit het laatste rekenblad (rekenblad.js; regel 3 en 7).
        state.rekenbladBatch = null;
        state.rekenbladRekenwijze = null;
        state.rekenbladKop = null;
        state.rekenbladKost = undefined;
        state.rekenbladHeeftGewicht = true;
        // Een voordeeg zonder eigen gewicht: zijn gewicht in het brood (kop.js, _laadVoordeegInOuder).
        state.voordeegInOuder = null;
        // In een proef getypte stuks per batch en gewichten per stuk: {product-id: {veld: getal}}.
        state.maakGetypt = {};
        // Het Wijzigen-venster van het blok (maak.js): {regel, veld, waarde} of null.
        state.maakVenster = null;
        // Weergave-keuze 1x/10x/20x/50x/eigen (weergave.js): alleen wat het scherm toont.
        weergaveState(state);
        // De melding bij het eerste gewicht- of procentvak (typuitleg.js).
        typuitlegState(state);
        Object.assign(state, eenheidState());
        printenState(state, config);
        // Gevolgkader (R5): allergeencode -> naam in de taal van de pagina.
        state.allergeenNamen = config.allergeen_namen || {};
        // Bewerk- en autocomplete-state (COMMIT_5).
        state.isDirty = false;
        state.prodDirty = false;
        // Voorraad-kaart (maak-artikel): opt-in per recept; load.js vult uit de API.
        state.houdVoorraad = false;
        state.uitgang = 'verkoop';
        // Of er sinds het laden een gram/%/koppelgewicht is gewijzigd (getypt.js zet hem).
        state._grammenGewijzigd = false;
        // Of er een echt stuksgewicht is (opgeslagen; _postLoadSetup). finalWeight is anders leeg
        // (regel 7). Typen kan niet meer (R16e): per stuk typt de bakker het batchgewicht.
        state._stuksgewichtIngevuld = false;
        state.lastDetail = null;
        state.activeIngredientCardId = null;
        state.activeIngredientUid = null;
        state.ingredientSearchQuery = '';
        state.ingredientSearchResults = [];
        state.ingredientSearchRecipes = [];
        state.pickerOpen = false;
        state.pickerQuery = '';
        state.pickerResults = [];
        state.pickerNewName = '';
        versieState(state);
        binnenkomstState(state);
        terugState(state);
        state.losSubrecept = null;
        versiePaneelState(state);
        versieDatumState(state);
        versieVergelijkState(state);
        getyptState(state);
        categorieState(state);

        // versiesMixin na saveMixin: met de schakelaar aan gaat opslaan naar de proef.
        return Object.assign(state, loadMixin, searchMixin, editingMixin, childrenMixin, pickerMixin, saveMixin, batchkopMixin, maakMixin, weergaveMixin, typuitlegMixin, variantslotMixin, gewichtveldMixin, eenheidMixin, aanvullenMixin, nieuwIngredientMixin, actionsMixin, basisdeegActionsMixin, versiesMixin, binnenkomstMixin, kopMixin, overMixin, categorieMixin, terugMixin, gevolgMixin, versiePaneelMixin, versieDatumMixin, versieVergelijkMixin, rekenbladMixin, getyptMixin, printenMixin, {
            init: async function () {
                this._setupUnsavedGuards();
                // Na elk rekenblad van de server dragen de kaarten zijn getallen (rekenblad.js, R9a);
                // het scherm herleidt niets en bouwt geen opslag-payload (plan oude invoer weg, O8).
                if (!this.recipeId) {
                    // Nieuw recept: er valt niets te laden, de inhoud mag meteen in beeld.
                    this.geladen = true;
                    return;
                }
                await this.loadRecipe(this.recipeId);
                this._postLoadSetup();
                this.laadCategorieen();
            },

            /** Na (her)laden: collapse, bron-vlaggen, step-keys, batch-cascade, calc. */
            _postLoadSetup: function () {
                // Receptversies: schakelaar, open proef en gedeelde subrecepten (versies.js).
                this._versiesNaLaden();
                this._losSubreceptNaLaden();
                // Terug (R4): na laden of opslaan begint de historie opnieuw.
                this._terugLeeg();
                this._lijstLeeg();
                this._grammenGewijzigd = false;
                this._stuksgewichtIngevuld = !!(this.lastDetail && this.lastDetail.final_weight);
                // Geen bron-stempel meer bij het laden: het gedrag van een veld
                // mag niet afhangen van onzichtbare historie ("wat er ooit is
                // ingevuld"). Elk veld werkt in elk recept hetzelfde; zie de
                // moduledocstring van editing.js.
                for (var i = 0; i < this.cards.length; i++) {
                    var card = this.cards[i];
                    // Het hoofddeeg van een variant (gekoppeld aan zijn basisdeeg) blijft open: daar
                    // horen de extra's, en dicht was "+ Ingrediënt" onvindbaar (sessie variantregel,
                    // 7 dec 2026). Andere subrecepten starten dicht.
                    if (isSubSection(card) && card.type !== CARD_TYPES.HOOFDDEEG) card.collapsed = true;
                    var steps = card.preparation_steps || [];
                    for (var s = 0; s < steps.length; s++) {
                        if (!steps[s]._uid) steps[s]._uid = 'step-' + card.id + '-' + s;
                    }
                }
                // Geen schaal bij openen, opslaan of een proef openen: de kaarten houden de
                // opgeslagen getallen tot het rekenblad van de server er is (bakkersregels 1 en 6).
                this.triggerCalculate();
            },

            /** Verse server-staat na opslaan (normalisaties, ids). */
            reloadAfterSave: async function () {
                await this.loadRecipe(this.recipeId);
                this._postLoadSetup();
            },

            _hoofddeegCard: function () {
                for (var i = 0; i < this.cards.length; i++) {
                    if (this.cards[i].type === CARD_TYPES.HOOFDDEEG) return this.cards[i];
                }
                return null;
            },

            /** Alias voor basisdeegActionsMixin (sheet-contract: hoofddeegCard zonder underscore). */
            hoofddeegCard: function () {
                return this._hoofddeegCard();
            },

            // --- Helpers voor searchMixin (wizard-contract) ---
            getCardById: function (cardId) {
                for (var i = 0; i < this.cards.length; i++) {
                    if (this.cards[i].id === cardId) return this.cards[i];
                }
                return null;
            },
            _ingredientIdx: function (card, uid) {
                for (var i = 0; i < card.ingredients.length; i++) {
                    if (card.ingredients[i].uid === uid) return i;
                }
                return -1;
            },

            // --- Unsaved-guards ---
            _setupUnsavedGuards: function () {
                var self = this;
                window.addEventListener('beforeunload', function (e) {
                    if (!self.isDirty && !self.prodDirty) return;
                    e.preventDefault();
                    e.returnValue = '';
                });
                document.addEventListener('click', function (e) {
                    if (!self.isDirty && !self.prodDirty) return;
                    var anchor = e.target.closest ? e.target.closest('a[href]') : null;
                    if (!anchor) return;
                    var href = anchor.getAttribute('href');
                    if (!href || href.charAt(0) === '#' || anchor.target === '_blank') return;
                    e.preventDefault();
                    confirm({
                        title: gettext('Niet-opgeslagen wijzigingen'),
                        desc: gettext('Je hebt wijzigingen die nog niet zijn opgeslagen. Weet je zeker dat je weg wilt?'),
                        confirmText: gettext('Weggaan zonder opslaan'),
                        danger: true,
                        onConfirm: function () {
                            self.isDirty = false;
                            self.prodDirty = false;
                            window.location.href = href;
                        },
                    });
                }, true);
            },

            // --- Secties (platte lijst in productie-volgorde) ---
            sections: function () {
                return orderSections(this.cards);
            },
            isSub: isSubSection,
            isDerived: isDerivedSection,
            /** Link naar een subrecept; ?van= laat dat scherm een knop terug naar dit recept tonen. */
            openUrl: function (card) {
                var url = openRecipeUrl(card);
                return url && this.recipeId ? url + '?van=' + this.recipeId : url;
            },
            canUsePct: canUsePct,

            // --- Rij-handlers die own- en child-secties uniform bedienen ---
            // Elk getal gaat als wijziging naar de server (getypt.js, R9b2); het scherm rekent niet.
            onAnyGramInput: function (card, ing, value) {
                if (this.gramOpSlot(card, ing)) return this._ververs();
                this._lijstTyp('gram', card, ing, value);
            },
            onAnyPctInput: function (card, ing, value) {
                this._lijstTyp('pct', card, ing, value);
            },
            onAnyNameInput: function (card, ing) {
                if (sectionEditMode(card) === 'child') this.onChildNameInput(card, ing);
                else this.onNameInput(card, ing);
            },
            addRowAny: function (card, ing) {
                if (this._naarLegeRegel(card)) return;
                this._bewaarStap();
                this.addRowAfter(card, ing);
            },
            removeRowAny: function (card, ing) {
                this._lijstWeg(card, ing);
            },

            // --- Zijpaneel-kaarten (read-only uit het detail-antwoord) ---
            sideAllergens: function () {
                var server = (this.lastDetail && this.lastDetail.aggregated_allergens) || [];
                // Ook wat er nu in het scherm staat, niet pas na opslaan (klikproef 11 dec, punt 6).
                return allergenenMetRegels(server, this.cards, this.allergeenNamen);
            },
            sideAllergensMissing: function () {
                return (this.lastDetail && this.lastDetail.allergen_missing_ingredients) || [];
            },
            /** Producten met een eigen declaratietekst die een nieuw allergeen mogelijk mist (1a). */
            sideDeclaratieMist: function () {
                return (this.lastDetail && this.lastDetail.declaratie_mist) || [];
            },
            sideUsedIn: function () {
                return (this.lastDetail && this.lastDetail.used_in) || { recipes: [], products: [] };
            },
            sideCost: function () {
                // Het laatste rekenblad (ook het voorbeeld tijdens het wijzigen) gaat voor het
                // detail-antwoord, anders bleef de prijs staan bij een nieuw ingrediënt in een proef.
                if (this.rekenbladKost !== undefined) return this.rekenbladKost;
                return (this.lastDetail && this.lastDetail.cost_summary) || null;
            },
            euro: function (value) {
                var amount = parseFloat(value);
                // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
                return isNaN(amount) ? '-' : window.BoBedrag.bedrag(amount);
            },

            sideHydration: function () {
                return (this.lastDetail && this.lastDetail.hydration_summary) || null;
            },

            /** Weekwater-toggle op vloeistof-rijen: bakker beslist, geen heuristiek. */
            toggleWeekwater: function (card, ing) {
                // Een wijziging `weekwater` (getypt.js, O2b).
                this._lijstWeekwater(card, ing);
            },

            /** Productie-input: een wijziging voor de server (getypt.js); het scherm rekent niet. */
            onProdInput: function (field, value) {
                if (field === 'batchInvoer' && value && this.weigerPerBatch()) return;
                this._lijstProd(field, value);
            },

            // --- Batch-invoer (batch-opbrengst): weergave-helpers voor de kaart ---
            isVerbruikBatch: function () {
                return this.batchInvoer && this.uitgang === 'verbruik';
            },
            /** De batch en het stuk na bakken van het rekenblad (R9a); het scherm telt niets op. */
            batchGrams: function () {
                return this.rekenbladBatch;
            },
            batchDerived: function () {
                return this.rekenbladKop ? this.rekenbladKop.stuk : null;
            },
            /** Productieveld met komma ("2,5"), zie schermgram.js kommaVeld. */
            kommaVeld: function (waarde) {
                return kommaVeld(waarde);
            },
            batchDerivedLabel: function () {
                // "afgeleid uit jouw recept: 4.389 g deeg / 42 stuks" (mockup kaart 2/3).
                var grams = this.batchGrams();
                if (!(grams > 0)) return gettext('batch vereist getypte grammen in de structuur');
                var qty = parseInt(this.quantity, 10) || 0;
                if (qty < 1) return gettext('vul een batchgrootte in');
                return zin(gettext('afgeleid uit jouw recept: %(gram)s g deeg / %(aantal)s stuks'), { gram: gramTekst(grams), aantal: qty });
            },
            batchGramsDisplay: function () {
                var grams = this.batchGrams();
                return grams > 0 ? gramTekst(grams) : '-';
            },
            batchGewichtLabel: function () {
                // Verbruik-artikel (mockup kaart 4): 1 batch = het getypte gewicht.
                var grams = this.batchGrams();
                if (!(grams > 0)) return gettext('batch vereist getypte grammen in de structuur');
                return zin(gettext('1 batch = %(gram)s g (jouw getypte grammen)'), { gram: gramTekst(grams) });
            },


            /** Of dit recept een echt stuksgewicht heeft (opgeslagen of door de bakker getypt). */
            _heeftStuksgewicht: function () {
                return !!this._stuksgewichtIngevuld;
            },

            /** Voorraad-kaart: opt-in + uitgang. Raakt de calc niet, alleen opslaan. */
            onVoorraadInput: function (field, value) {
                this[field] = value;
                // Voorraad en uitgang rekenen niet: in de lijst gaan ze als kop mee (O2b).
                if (this._lijstKop()) return;
                this.prodDirty = true;
            },

            /** Koppel-gewicht van een directe subrecept-sectie (head-input). */
            compositionValue: function (card) {
                var hoofddeeg = this._hoofddeegCard();
                if (hoofddeeg) {
                    for (var i = 0; i < hoofddeeg.ingredients.length; i++) {
                        var row = hoofddeeg.ingredients[i];
                        if (row.childRef && row.childRef.cardId === card.id) {
                            return this.gramValue(row);
                        }
                    }
                }
                return this.sectionTotal(card);
            },
            meelStatus: function (card) {
                return meelCheck(card);
            },
            /**
             * Gewicht zonder meel: de uitleg waarom er geen % komt (oranje 10 dec, 6). Alleen op
             * het hoofddeeg van een nieuw recept: een rozijnenweek, een variant of een vulling
             * heeft geen eigen meel en hoeft die uitleg niet.
             */
            meelOntbreekt: function (card) {
                if (this.recipeId || card !== this._hoofddeegCard() || card.source) return false;
                return meelOntbreekt(card);
            },
            toggleSection: function (card) {
                if (!isSubSection(card)) return;  // eigen secties blijven open
                card.collapsed = !card.collapsed;
            },

            roleLabel: function (card) {
                if (card.type === CARD_TYPES.VOORBEREIDING) return gettext('Voorbereiding');
                if (card.type === CARD_TYPES.AFWERKING) return gettext('Afwerking');
                if (card.type === CARD_TYPES.BASISDEEG) return gettext('Basisdeeg');
                if (!card.linked_recipe_id) {
                    // Op het scherm van een desem of voordeeg is het eigen blok geen hoofddeeg:
                    // Ruben (3 dec 2026) las "Hoofddeeg" als zijn croissantdeeg.
                    // Waar het in zit, zeggen de band bovenin en de zijbalk (klikproef 9 dec, punt 7);
                    // de bloknaam is al de naam van het recept.
                    if (this.gebruiktInAantal() > 0) return '';
                    return gettext('Hoofddeeg · dit recept');
                }
                return gettext('Subrecept');
            },
            /** Aantal recepten dat dit recept als desem/voordeeg gebruikt (0 = gewoon recept). */
            gebruiktInAantal: function () {
                var d = this.lastDetail || {};
                return ((d.used_in && d.used_in.recipes) || []).length;
            },
            /** Het recept waar de bakker vandaan kwam (?van=), als dat dit recept gebruikt; anders null. */
            terugRecept: function () {
                var van = null;
                try { van = parseInt(new URLSearchParams(window.location.search).get('van'), 10); } catch (e) { van = null; }
                if (!van) return null;
                var d = this.lastDetail || {};
                var recepten = (d.used_in && d.used_in.recipes) || [];
                for (var i = 0; i < recepten.length; i++) {
                    if (recepten[i].id === van) return recepten[i];
                }
                return null;
            },
            /** Band bovenaan een desem-/voordeegscherm (Ruben, 3 dec 2026): waar je bent en voor wie het geldt. */
            desemBandTekst: function () {
                // Bij wijzigen zegt de regel boven de opslagknop (V-gevolg) het al (punt 7).
                var n = this.gebruiktInAantal();
                if (n < 1 || this.vGevolgTekst()) return '';
                var naam = (this.lastDetail && this.lastDetail.name) || '';
                if (n === 1) {
                    return zin(gettext('Je zit in %(naam)s, gebruikt in 1 ander recept. Wat je hier wijzigt, geldt ook daar.'), { naam: naam });
                }
                return zin(gettext('Je zit in %(naam)s, gebruikt in %(aantal)s recepten. Wat je hier wijzigt, geldt voor al die recepten.'), { naam: naam, aantal: n });
            },
            terugTekst: function () {
                var r = this.terugRecept();
                return r ? zin(gettext('Terug naar %(naam)s'), { naam: r.name }) : '';
            },
            /** Bloknaam: op een desem-/voordeegscherm heet het eigen blok naar het recept zelf. */
            blokNaam: function (card) {
                if (!card.linked_recipe_id && this.gebruiktInAantal() > 0 && this.lastDetail && this.lastDetail.name) {
                    return this.lastDetail.name;
                }
                return card.name;
            },
            /** Linktekst naar het eigen scherm van een subrecept: zegt waar je heen gaat. */
            openLinkTekst: function (card) {
                var n = card.used_in_count || 0;
                if (n >= 2) {
                    return zin(gettext('%(naam)s apart openen · geldt voor %(aantal)s recepten'), { naam: card.name, aantal: n });
                }
                return zin(gettext('%(naam)s apart openen'), { naam: card.name });
            },
            blockClass: function (card) {
                if (card.type === CARD_TYPES.AFWERKING) return 'rd-block--finish';
                if (!card.linked_recipe_id) return 'rd-block--main';
                if (card.type === CARD_TYPES.VOORBEREIDING) return 'rd-block--prep';
                return 'rd-block--main';
            },
            subtotalClass: function (card) {
                if (card.type === CARD_TYPES.AFWERKING) return 'rd-sub--finish';
                if (!card.linked_recipe_id) return 'rd-sub--main';
                if (card.type === CARD_TYPES.VOORBEREIDING) return 'rd-sub--prep';
                return 'rd-sub--main';
            },

            // --- Input-weergave (kale getallen; eenheid staat in de kolom) ---
            pctValue: function (ing) {
                var pct = parseFloat(ing.percentage);
                if (isNaN(pct)) return '';
                return (pct === Math.floor(pct) ? String(pct) : String(parseFloat(pct.toFixed(1)))).replace('.', ',');
            },

            /** Het gewicht van een regel: wat de kaart draagt, van het rekenblad of getypt (R9a). */
            rowGrams: function (card, ing) {
                var gram = parseFloat(ing.amount_grams);
                return isNaN(gram) ? null : gram;
            },
            rowPctDisplay: function (ing) {
                return this.pctValue(ing);
            },
        });
    });
});
