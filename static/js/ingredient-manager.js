/* ───────────────────────────────────────────
   Ingredient Manager – Alpine.js component
   /recipes/ingredienten/
   QuickView pattern with create/edit/archive
   ─────────────────────────────────────────── */

/* Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands. */
var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
var ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
var pgettext = window.django && typeof django.pgettext === 'function' ? django.pgettext : function (c, s) { return s; };
var zin = function (fmt, waarden) { return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; }); };

/* Voedingswaarde-helper: behoud een expliciete 0 (knop "Geen voedingswaarden").
   `x || null` zou een ingevulde 0 als leeg wegschrijven; dit mapt alleen
   echt-lege waarden naar null. */
function nutritionNumOrNull(v) {
    return (v === '' || v === null || v === undefined) ? null : v;
}

/* Naam van een categorie in de paginataal, uit de keuzes die de pagina meegeeft
   ([{ value, label }]). Een onbekende of lege sleutel blijft staan zoals hij is. */
function categorieNaam(sleutel, keuzes) {
    var lijst = keuzes || [];
    for (var i = 0; i < lijst.length; i++) {
        if (lijst[i].value === sleutel) return lijst[i].label;
    }
    return sleutel || '';
}

/* ── Changelog helper (herbruikbaar) ── */

function formatChangelogDelta(changes, categorieen) {
    const ALLERGEN_LABELS = {};
    try {
        JSON.parse(document.getElementById('allergens-data').textContent)
            .forEach(function (a) { ALLERGEN_LABELS[a.code] = a.label; });
    } catch (_) { /* noop */ }

    var lines = [];
    if (changes.cost_per_kg) {
        // Alleen weergave: dezelfde notatie als het filter `bedrag` (NL-23a).
        var oldVal = changes.cost_per_kg.old
            ? window.BoBedrag.bedrag(parseFloat(changes.cost_per_kg.old))
            : '\u2013';
        var newVal = changes.cost_per_kg.new
            ? window.BoBedrag.bedrag(parseFloat(changes.cost_per_kg.new))
            : '\u2013';
        lines.push(zin(gettext('Kostprijs: %(oud)s → %(nieuw)s'), { oud: oldVal, nieuw: newVal }));
    }
    if (changes.allergens) {
        var oldSet = changes.allergens.old || [];
        var newSet = changes.allergens.new || [];
        var added = newSet.filter(function (c) { return oldSet.indexOf(c) === -1; });
        var removed = oldSet.filter(function (c) { return newSet.indexOf(c) === -1; });
        var parts = [];
        added.forEach(function (c) { parts.push('+' + (ALLERGEN_LABELS[c] || c)); });
        removed.forEach(function (c) { parts.push('-' + (ALLERGEN_LABELS[c] || c)); });
        if (parts.length) lines.push(zin(gettext('Allergenen: %(lijst)s'), { lijst: parts.join(', ') }));
    }
    if (changes.name) {
        lines.push(zin(gettext('Naam: %(oud)s → %(nieuw)s'), { oud: changes.name.old, nieuw: changes.name.new }));
    }
    if (changes.category) {
        lines.push(zin(gettext('Categorie: %(oud)s → %(nieuw)s'), {
            oud: categorieNaam(changes.category.old, categorieen),
            nieuw: categorieNaam(changes.category.new, categorieen)
        }));
    }
    if (changes.nutrition) {
        lines.push(gettext('Voedingswaarden bijgewerkt'));
    }
    return lines;
}

/* Melding in het ingrediëntvenster als de categorie van of naar bloem gaat (R13b, tekst akkoord
   de productowner 8 dec, 1a): het meelvinkje hoort bij de regel, bestaande recepten tellen pas anders als
   de bakker het ingrediënt daar opnieuw kiest. Leeg zonder recepten of zonder bloemwissel. */
function bloemMelding(oud, nieuw, aantal) {
    if (!(aantal > 0) || oud === nieuw || (oud !== 'bloem' && nieuw !== 'bloem')) return '';
    return zin(ngettext(
        'Dit ingrediënt staat in %(aantal)s recept. Daar telt het pas anders als je het in dat recept opnieuw kiest.',
        'Dit ingrediënt staat in %(aantal)s recepten. Daar telt het pas anders als je het in dat recept opnieuw kiest.',
        aantal
    ), { aantal: aantal });
}

function ingredientManager() {
    return {
        /* ── State ── */
        ingredients: [],
        archivedIngredients: [],
        allAllergens: [],
        allergenHints: {},
        categories: [],
        searchQuery: '',
        categoryFilter: '',
        activeTab: 'all',
        weetje: null,

        /* QV state */
        qvOpen: false,
        qvData: null,
        qvIndex: -1,
        qvMode: 'detail',
        qvLoading: false,
        qvChangelogOpen: false,
        qvSaveState: '',

        /* Create form */
        createForm: { name: '', category: 'overig', unit: 'g', allergens: [], cost_per_kg: null, energy_kj: null, fat: null, saturated_fat: null, carbohydrates: null, sugars: null, protein: null, salt: null },

        /* ── Init ── */
        init: function () {
            this.ingredients = JSON.parse(document.getElementById('ingredients-data').textContent);
            this.archivedIngredients = JSON.parse(document.getElementById('archived-ingredients-data').textContent);
            this.allAllergens = JSON.parse(document.getElementById('allergens-data').textContent);
            this.allergenHints = JSON.parse(document.getElementById('allergen-hints-data').textContent);
            this.categories = JSON.parse(document.getElementById('category-choices-data').textContent);

            // Vanuit het receptscherm: ?tab=aandacht opent Aandacht nodig.
            if (new URLSearchParams(window.location.search).get('tab') === 'aandacht') {
                this.activeTab = 'attention';
            }

            // Weetje rotation
            var weetjeSelf = this;
            loadWeetje().then(function (w) { weetjeSelf.weetje = w; });

            // Keyboard shortcuts
            var self = this;
            this._keyHandler = function (e) {
                if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'SELECT') return;
                if (self.qvOpen) {
                    if (e.key === 'Escape') { self.closeQuickView(); e.preventDefault(); }
                    if (e.key === 'j' || e.key === 'ArrowDown') { self.qvNav(1); e.preventDefault(); }
                    if (e.key === 'k' || e.key === 'ArrowUp') { self.qvNav(-1); e.preventDefault(); }
                }
            };
            document.addEventListener('keydown', this._keyHandler);
        },

        destroy: function () {
            if (this._keyHandler) {
                document.removeEventListener('keydown', this._keyHandler);
            }
        },

        /* ── CSRF ── */
        _csrf: function () {
            var el = document.querySelector('[name=csrfmiddlewaretoken]');
            if (el) return el.value;
            var m = document.cookie.match(/csrftoken=([^;]+)/);
            return m ? m[1] : '';
        },

        /* ── Computed: completeness ── */
        get totalCount() { return this.ingredients.length; },
        // Klaar = bevestigd: een ingrediënt met "Nog bevestigen" telt niet (bakkersproef 9 dec 2026).
        get allergenCompleteCount() { return this.ingredients.filter(function (i) { return !i.allergens_unconfirmed && ((i.allergens && i.allergens.length > 0) || i.allergen_free); }).length; },
        get costCompleteCount() { return this.ingredients.filter(function (i) { return i.cost_per_kg; }).length; },
        get nutritionCompleteCount() { return this.ingredients.filter(function (i) { return i.nutrition_complete; }).length; },
        get allergenPct() { return this.totalCount ? Math.round(this.allergenCompleteCount / this.totalCount * 100) : 0; },
        get costPct() { return this.totalCount ? Math.round(this.costCompleteCount / this.totalCount * 100) : 0; },
        get nutritionPct() { return this.totalCount ? Math.round(this.nutritionCompleteCount / this.totalCount * 100) : 0; },

        /* ── Computed: tab counts ── */
        get allCount() { return this.ingredients.length; },
        get needsAttentionCount() {
            return this.ingredients.filter(this.needsAttention).length;
        },
        get archivedCount() { return this.archivedIngredients.length; },

        /* ── Computed: filtered list ── */
        get filteredIngredients() {
            var self = this;
            var result;

            if (this.activeTab === 'archived') {
                result = this.archivedIngredients.slice();
            } else if (this.activeTab === 'attention') {
                result = this.ingredients.filter(this.needsAttention);
            } else {
                result = this.ingredients.slice();
            }

            if (this.categoryFilter) {
                result = result.filter(function (i) { return i.category === self.categoryFilter; });
            }
            if (this.searchQuery.trim()) {
                var q = this.searchQuery.toLowerCase();
                result = result.filter(function (i) { return i.name.toLowerCase().includes(q); });
            }
            return result.sort(function (a, b) {
                var aNeeds = self.needsAttention(a) ? 0 : 1;
                var bNeeds = self.needsAttention(b) ? 0 : 1;
                if (aNeeds !== bNeeds) return aNeeds - bNeeds;
                return a.name.localeCompare(b.name);
            });
        },

        /* ── Computed: QV nav ── */
        get qvHasPrev() { return this.qvIndex > 0; },
        get qvHasNext() { return this.qvIndex < this.filteredIngredients.length - 1; },
        get qvCounter() { return zin(gettext('%(nummer)s van %(totaal)s'), { nummer: this.qvIndex + 1, totaal: this.filteredIngredients.length }); },

        /* ── Methods: helpers ── */
        /**
         * Aandacht nodig: allergenen onbevestigd (ook ongebruikt), of in gebruik en allergenen of
         * de prijs ontbreken. Voedingswaarden niet: die staan rustig in de rij (voedingOntbreekt; proef
         * als Ruben 6 dec 2026, M5, de productowner 7 dec keuze b). Zelfde regel als de server
         * (recipes/views/list_detail.py _heeft_aandacht_nodig).
         */
        needsAttention: function (ing) {
            // Onbevestigde allergenen tellen ook zonder recept: een nieuw ingrediënt op "Nog
            // bevestigen" hoort hier meteen (bakkersproef 10 dec 2026, oranje).
            if (ing.allergens_unconfirmed) return true;
            return ing.usage_count > 0 && (
                (!ing.allergens || ing.allergens.length === 0) && !ing.allergen_free
                || ing.cost_per_kg == null
            );
        },
        /** In gebruik en nog zonder voedingswaarden: grijze tekst in de rij, geen teken. */
        voedingOntbreekt: function (ing) {
            return ing.usage_count > 0 && !ing.nutrition_complete;
        },
        attentionReason: function (ing) {
            var missing = [];
            if ((!ing.allergens || ing.allergens.length === 0) && !ing.allergen_free) missing.push(pgettext('ontbrekend onderdeel van een ingrediënt', 'allergenen'));
            else if (ing.allergens_unconfirmed) missing.push(pgettext('ontbrekend onderdeel van een ingrediënt', 'allergenen bevestigen'));
            if (ing.cost_per_kg == null) missing.push(pgettext('ontbrekend onderdeel van een ingrediënt', 'prijs'));
            return missing.length ? zin(gettext('Aandacht nodig: %(onderdelen)s ontbreekt'), { onderdelen: missing.join(', ') }) : '';
        },

        /** Nieuw-ingrediënt-modal in modus Aanvullen: soort, allergenen en prijs bevestigen. */
        aanvullen: function (ing) {
            var self = this;
            if (!ing || !window.NieuwIngredientModal) return;
            window.NieuwIngredientModal.open({ modus: 'aanvullen', ingredient: ing }).then(function (r) {
                if (!r) return;
                ing.category = r.category;
                ing.allergens = r.allergens;
                ing.allergen_free = r.allergen_free;
                ing.allergens_unconfirmed = r.allergenen_onbevestigd;
                ing.cost_per_kg = r.cost_per_kg;
                if (self.qvData && self.qvData.id === ing.id) self.openQuickView(ing.id);
            });
        },
        /** Het ingrediënt in het QuickView-paneel als zijn allergenen nog onbevestigd zijn, anders null. */
        qvOnbevestigd: function () {
            var id = this.qvData && this.qvData.id;
            if (!id) return null;
            return this.ingredients.find(function (i) { return i.id === id && i.allergens_unconfirmed; }) || null;
        },

        allergenLabel: function (code) {
            var a = this.allAllergens.find(function (al) { return al.code === code; });
            return a ? a.label : code;
        },

        categorieNaam: function (sleutel) {
            return categorieNaam(sleutel, this.categories);
        },

        /** Bij wijzigen: de bloemmelding tegen de categorie van vóór het wijzigen (R13b). */
        qvBloemMelding: function () {
            if (this.qvMode !== 'edit' || !this.qvData || !this._editBackup) return '';
            return bloemMelding(this._editBackup.category, this.qvData.category, this.qvData.active_recipe_count || 0);
        },

        /* ── Methods: QV open/close/nav ── */
        openQuickView: function (id) {
            var self = this;
            var idx = this.filteredIngredients.findIndex(function (i) { return i.id === id; });
            if (idx === -1) return;

            this.qvIndex = idx;
            this.qvMode = 'detail';
            this.qvLoading = true;
            this.qvOpen = true;
            this.qvSaveState = '';
            this._resetChangelog();

            fetch('/recipes/api/ingredients/' + id + '/detail/', { credentials: 'same-origin' })
                .then(function (resp) { return resp.json(); })
                .then(function (data) {
                    self.qvData = data;
                    self.qvLoading = false;
                })
                .catch(function () {
                    self.qvLoading = false;
                });
        },

        closeQuickView: function () {
            this.qvOpen = false;
            this.qvData = null;
            this.qvIndex = -1;
            this.qvMode = 'detail';
            this.qvSaveState = '';
            this._resetChangelog();
        },

        qvNav: function (dir) {
            var newIdx = this.qvIndex + dir;
            if (newIdx < 0 || newIdx >= this.filteredIngredients.length) return;
            var ing = this.filteredIngredients[newIdx];
            this.openQuickView(ing.id);
        },

        _resetChangelog: function () {
            this.qvChangelogOpen = false;
        },

        /* ── Methods: QV allergens ── */
        isQvAllergenSelected: function (code) {
            if (this.qvMode === 'create') {
                return this.createForm.allergens.indexOf(code) !== -1;
            }
            return this.qvData && this.qvData.allergens && this.qvData.allergens.indexOf(code) !== -1;
        },

        toggleQvAllergen: function (code) {
            var arr;
            if (this.qvMode === 'create') {
                arr = this.createForm.allergens;
            } else if (this.qvData) {
                if (!this.qvData.allergens) this.qvData.allergens = [];
                arr = this.qvData.allergens;
            } else {
                return;
            }
            var idx = arr.indexOf(code);
            if (idx === -1) {
                arr.push(code);
            } else {
                arr.splice(idx, 1);
            }
        },

        addSuggestedAllergen: function (code) {
            this.toggleQvAllergen(code);
            if (this.qvMode !== 'create') {
                this.saveIngredient();
            }
        },

        getQvSuggestions: function () {
            var name, allergens;
            if (this.qvMode === 'create') {
                if (!this.createForm.name) return [];
                name = this.createForm.name.toLowerCase();
                allergens = this.createForm.allergens || [];
            } else if (this.qvData) {
                name = this.qvData.name.toLowerCase();
                allergens = this.qvData.allergens || [];
            } else {
                return [];
            }
            var self = this;
            var suggestions = [];
            for (var code in this.allergenHints) {
                if (allergens.indexOf(code) !== -1) continue;
                var terms = this.allergenHints[code];
                for (var t = 0; t < terms.length; t++) {
                    if (name.includes(terms[t])) {
                        suggestions.push({
                            code: code,
                            label: self.allergenLabel(code),
                            matched_term: terms[t],
                        });
                        break;
                    }
                }
            }
            return suggestions;
        },

        /* ── Methods: save (update) ── */
        saveIngredient: function () {
            if (this.qvMode === 'create') {
                this.saveNewIngredient();
                return;
            }
            if (!this.qvData) return;
            var self = this;
            var id = this.qvData.id;

            fetch('/recipes/api/ingredients/' + id + '/update/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                },
                body: JSON.stringify({
                    name: this.qvData.name,
                    category: this.qvData.category,
                    unit: this.qvData.unit,
                    allergens: this.qvData.allergens || [],
                    cost_per_kg: this.qvData.cost_per_kg || null,
                    allergen_free: this.qvData.allergen_free || false,
                    energy_kj: nutritionNumOrNull(this.qvData.energy_kj),
                    fat: nutritionNumOrNull(this.qvData.fat),
                    saturated_fat: nutritionNumOrNull(this.qvData.saturated_fat),
                    carbohydrates: nutritionNumOrNull(this.qvData.carbohydrates),
                    sugars: nutritionNumOrNull(this.qvData.sugars),
                    protein: nutritionNumOrNull(this.qvData.protein),
                    salt: nutritionNumOrNull(this.qvData.salt),
                }),
            })
                .then(function (resp) {
                    if (!resp.ok) return resp.json().then(function (d) { throw new Error(d.error || gettext('Fout')); });
                    return resp.json();
                })
                .then(function (data) {
                    // Sync table data (splice for Alpine reactivity)
                    var idx = self.ingredients.findIndex(function (i) { return i.id === id; });
                    if (idx !== -1) {
                        var hasNutrition = data.energy_kj != null && data.fat != null &&
                            data.saturated_fat != null && data.carbohydrates != null &&
                            data.sugars != null && data.protein != null && data.salt != null;
                        var updated = Object.assign({}, self.ingredients[idx], {
                            name: data.name,
                            category: data.category,
                            allergens: data.allergens,
                            cost_per_kg: data.cost_per_kg,
                            allergen_free: data.allergen_free,
                            // De bevestigstand van de server: "Nog bevestigen" loopt mee zonder
                            // herladen (koude blik d89dfcc32, L1).
                            allergens_unconfirmed: !!data.allergenen_onbevestigd,
                            nutrition_complete: hasNutrition,
                        });
                        self.ingredients.splice(idx, 1, updated);
                    }
                    if (self.qvData && self.qvData.id === id) {
                        self.qvData.allergenen_onbevestigd = !!data.allergenen_onbevestigd;
                        self.qvData.allergen_free = data.allergen_free;
                        self.qvData.allergens = data.allergens;
                    }
                    // Clear backup and return to read-only
                    self._editBackup = null;
                    self.qvMode = 'detail';
                    showToast('success', gettext('Ingrediënt opgeslagen'));
                })
                .catch(function (err) {
                    showToast('error', err.message || gettext('Opslaan mislukt'));
                });
        },

        /* ── Methods: edit mode ── */
        startEditing: function () {
            this._editBackup = JSON.parse(JSON.stringify(this.qvData));
            this.qvMode = 'edit';
        },

        cancelEditing: function () {
            if (this._editBackup) {
                this.qvData = this._editBackup;
                this._editBackup = null;
            }
            this.qvMode = 'detail';
        },

        /* ── Methods: archive ── */
        archiveIngredient: function () {
            if (!this.qvData) return;
            var self = this;
            var id = this.qvData.id;
            var count = this.qvData.active_recipe_count || 0;

            showConfirm({
                title: gettext('Ingrediënt archiveren'),
                desc: count > 0
                    ? zin(ngettext(
                        'Dit ingrediënt wordt gebruikt in %(aantal)s actief recept. Weet je het zeker?',
                        'Dit ingrediënt wordt gebruikt in %(aantal)s actieve recepten. Weet je het zeker?',
                        count), { aantal: count })
                    : zin(gettext('Weet je zeker dat je “%(naam)s” wilt archiveren?'), { naam: this.qvData.name }),
                confirmText: gettext('Archiveren'),
                danger: true,
                onConfirm: function () {
                    fetch('/recipes/api/ingredients/' + id + '/archive/', {
                        method: 'POST',
                        credentials: 'same-origin',
                        headers: { 'X-CSRFToken': self._csrf() },
                    })
                        .then(function (resp) {
                            if (!resp.ok) throw new Error(gettext('Archiveren mislukt'));
                            return resp.json();
                        })
                        .then(function () {
                            var idx = self.ingredients.findIndex(function (i) { return i.id === id; });
                            if (idx !== -1) {
                                var removed = self.ingredients.splice(idx, 1)[0];
                                removed.is_active = false;
                                self.archivedIngredients.push(removed);
                            }
                            self.closeQuickView();
                        })
                        .catch(function (err) {
                            showToast('error', err.message || gettext('Archiveren mislukt'));
                        });
                },
            });
        },

        /* ── Methods: create ── */
        openCreateMode: function () {
            this.createForm = { name: '', category: 'overig', unit: 'g', allergens: [], cost_per_kg: null, energy_kj: null, fat: null, saturated_fat: null, carbohydrates: null, sugars: null, protein: null, salt: null };
            this.qvMode = 'create';
            this.qvData = null;
            this.qvIndex = -1;
            this.qvOpen = true;
            this.qvSaveState = '';
            this._resetChangelog();
        },

        clearNutrition: function () {
            // "Geen voedingswaarden": zet de 7 velden expliciet op 0 (bijv. water).
            // String '0' zodat beide grids (create x-model, edit :value="x || ''")
            // de 0 tonen; nutritionNumOrNull bewaart 'm bij opslaan.
            var f = (this.qvMode === 'create') ? this.createForm : this.qvData;
            if (!f) return;
            f.energy_kj = '0';
            f.fat = '0';
            f.saturated_fat = '0';
            f.carbohydrates = '0';
            f.sugars = '0';
            f.protein = '0';
            f.salt = '0';
        },

        saveNewIngredient: function () {
            var self = this;
            var payload = {
                name: this.createForm.name.trim(),
                category: this.createForm.category,
                allergens: this.createForm.allergens,
                cost_per_kg: this.createForm.cost_per_kg || null,
                energy_kj: nutritionNumOrNull(this.createForm.energy_kj),
                fat: nutritionNumOrNull(this.createForm.fat),
                saturated_fat: nutritionNumOrNull(this.createForm.saturated_fat),
                carbohydrates: nutritionNumOrNull(this.createForm.carbohydrates),
                sugars: nutritionNumOrNull(this.createForm.sugars),
                protein: nutritionNumOrNull(this.createForm.protein),
                salt: nutritionNumOrNull(this.createForm.salt),
            };
            if (!payload.name) {
                showToast('error', gettext('Ingrediëntnaam is verplicht'));
                return;
            }

            fetch('/recipes/api/ingredients/create/', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {
                    'Content-Type': 'application/json',
                    'X-CSRFToken': this._csrf(),
                },
                body: JSON.stringify(payload),
            })
                .then(function (resp) {
                    var status = resp.status;
                    return resp.json().then(function (data) { return { status: status, data: data }; });
                })
                .then(function (result) {
                    if (result.status === 201) {
                        var d = result.data;
                        var hasNutrition = d.energy_kj != null && d.fat != null &&
                            d.saturated_fat != null && d.carbohydrates != null &&
                            d.sugars != null && d.protein != null && d.salt != null;
                        self.ingredients.push({
                            id: d.id,
                            name: d.name,
                            category: d.category,
                            allergens: d.allergens,
                            cost_per_kg: d.cost_per_kg,
                            allergen_free: d.allergen_free,
                            allergens_unconfirmed: !!d.allergenen_onbevestigd,
                            usage_count: 0,
                            nutrition_complete: hasNutrition,
                        });
                        var parts = [];
                        var autoAllergens = d.auto_allergens || [];
                        if (autoAllergens.length > 0) {
                            var labels = autoAllergens.map(function (code) { return self.allergenLabel(code); });
                            parts.push(zin(gettext('Allergenen: %(lijst)s'), { lijst: labels.join(', ') }));
                        }
                        if (d.auto_nutrition) {
                            parts.push(gettext('Voedingswaarden automatisch ingevuld'));
                        }
                        if (parts.length > 0) {
                            showToast('success', zin(gettext('Ingrediënt aangemaakt. %(details)s'), { details: parts.join('. ') }));
                        } else {
                            showToast('success', gettext('Ingrediënt aangemaakt'));
                        }
                        self.openQuickView(result.data.id);
                    } else {
                        showToast('error', zin(gettext('Ingrediënt “%(naam)s” bestaat al'), { naam: result.data.name }));
                        self.openQuickView(result.data.id);
                    }
                })
                .catch(function () {
                    showToast('error', gettext('Aanmaken mislukt'));
                });
        },

        /* ── Methods: changelog ── */
        qvTimeAgo: function (isoStr) {
            var now = Date.now();
            var then = new Date(isoStr).getTime();
            var diffSec = Math.floor((now - then) / 1000);
            if (diffSec < 60) return gettext('zojuist');
            var diffMin = Math.floor(diffSec / 60);
            if (diffMin < 60) return zin(ngettext('%(aantal)s min geleden', '%(aantal)s min geleden', diffMin), { aantal: diffMin });
            var diffHour = Math.floor(diffMin / 60);
            if (diffHour < 24) return zin(ngettext('%(aantal)s uur geleden', '%(aantal)s uur geleden', diffHour), { aantal: diffHour });
            var diffDay = Math.floor(diffHour / 24);
            if (diffDay < 30) return zin(ngettext('%(aantal)s dag geleden', '%(aantal)s dagen geleden', diffDay), { aantal: diffDay });
            var diffMonth = Math.floor(diffDay / 30);
            return zin(ngettext('%(aantal)s maand geleden', '%(aantal)s maanden geleden', diffMonth), { aantal: diffMonth });
        },

        formatDelta: function (changes) {
            return formatChangelogDelta(changes, this.categories);
        },
    };
}
