document.addEventListener('alpine:init', () => {
    // Teksten in de paginataal via de statische catalogus; zonder catalogus blijft alles Nederlands.
    const gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };
    const ngettext = window.django && typeof django.ngettext === 'function' ? django.ngettext : function (een, meer, n) { return n === 1 ? een : meer; };
    const zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
    // Recept-quickview tijdelijk uit; zie openQuickView. true zet hem terug aan.
    const RECEPT_QUICKVIEW_AAN = false;
    Alpine.data('recipeList', () => ({
        recipes: [],
        activeTab: 'all',
        searchQuery: '',
        isSearching: false,
        sortField: null,
        sortDir: 'asc',
        showSortPopover: false,
        openMenuId: null,
        categoryMenuId: null,
        categories: [],

        // Action sheet state (mobile)
        asOpen: false,
        asRecipe: null,
        asCategoryOpen: false,

        // Weetje state
        weetje: null,

        // QuickView state
        qvOpen: false,
        qvData: null,
        qvLoading: false,
        qvIndex: -1,
        qvCalc: null,
        qvBlockState: {},
        qvBereidState: {},

        // Allergeen-controle-paneel (oplossen vanaf het ✗ in de lijst)
        allergenOpen: false,
        allergenRecipe: null,
        allergenList: [],
        allergenBusy: false,

        init() {
            const el = document.getElementById('recipes-data');
            if (el) {
                this.recipes = JSON.parse(el.textContent).map((r, i) => ({
                    ...r,
                    _idx: i,
                }));
            }

            const catEl = document.getElementById('categories-data');
            if (catEl) {
                this.categories = JSON.parse(catEl.textContent);
            }

            // Weetje rotation
            var self = this;
            loadWeetje().then(function (w) { self.weetje = w; });

            // Keyboard shortcuts
            this._keyHandler = (e) => {
                if (!this.qvOpen) return;
                // Don't capture when typing in inputs
                if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
                if (e.key === 'Escape') { this.closeQuickView(); e.preventDefault(); }
                if (e.key === 'j' || e.key === 'ArrowDown') { this.qvNav(1); e.preventDefault(); }
                if (e.key === 'k' || e.key === 'ArrowUp') { this.qvNav(-1); e.preventDefault(); }
            };
            document.addEventListener('keydown', this._keyHandler);
        },

        destroy() {
            if (this._keyHandler) {
                document.removeEventListener('keydown', this._keyHandler);
            }
        },

        get filteredRecipes() {
            let results = this.recipes.filter(r => {
                if (this.activeTab === 'linked') return r.product_name != null;
                return true;
            });

            if (this.searchQuery) {
                const q = this.searchQuery.toLowerCase();
                results = results.filter(r =>
                    r.name.toLowerCase().includes(q) ||
                    (r.category_name && r.category_name.toLowerCase().includes(q))
                );
            }

            if (this.sortField) {
                results = [...results].sort((a, b) => {
                    let cmp = 0;
                    if (this.sortField === 'name') {
                        cmp = a.name.localeCompare(b.name, 'nl');
                    } else if (this.sortField === 'category') {
                        cmp = (a.category_name || '').localeCompare(b.category_name || '', 'nl');
                    } else if (this.sortField === 'product') {
                        cmp = (a.product_name || '').localeCompare(b.product_name || '', 'nl');
                    } else if (this.sortField === 'yield_qty') {
                        cmp = (parseFloat(a.yield_qty) || 0) - (parseFloat(b.yield_qty) || 0);
                    } else if (this.sortField === 'ingredient_count') {
                        cmp = (a.ingredient_count || 0) - (b.ingredient_count || 0);
                    } else if (this.sortField === 'updated_at') {
                        cmp = a._idx - b._idx;
                    }
                    return this.sortDir === 'desc' ? -cmp : cmp;
                });
            }

            return results;
        },

        get qvType() {
            if (!this.qvData) return '';
            var hasComponents = (this.qvData.components && this.qvData.components.length > 0)
                || (this.qvData.nested_compositions && this.qvData.nested_compositions.length > 0);
            return hasComponents ? gettext('Samengesteld') : gettext('Simpel');
        },

        get qvIngredientCount() {
            if (!this.qvData) return 0;
            let count = this.qvData.ingredients ? this.qvData.ingredients.length : 0;
            if (this.qvData.components) {
                this.qvData.components.forEach(c => {
                    count += c.ingredients ? c.ingredients.length : 0;
                });
            }
            if (this.qvData.nested_compositions) {
                this.qvData.nested_compositions.forEach(n => {
                    count += n.ingredients ? n.ingredients.length : 0;
                });
            }
            return count;
        },

        get qvComponentCount() {
            if (!this.qvData) return 0;
            var count = this.qvData.components ? this.qvData.components.length : 0;
            count += this.qvData.nested_compositions ? this.qvData.nested_compositions.length : 0;
            return count;
        },

        get qvCounter() {
            return (this.qvIndex + 1) + ' van ' + this.filteredRecipes.length;
        },

        get qvHasPrev() {
            return this.qvIndex > 0;
        },

        get qvHasNext() {
            return this.qvIndex < this.filteredRecipes.length - 1;
        },

        _toggleQvBlock(key) {
            this.qvBlockState = { ...this.qvBlockState, [key]: !this.qvBlockState[key] };
        },
        _isQvBlockOpen(key) {
            return !!this.qvBlockState[key];
        },
        _toggleQvBereiding(key) {
            this.qvBereidState = { ...this.qvBereidState, [key]: !this.qvBereidState[key] };
        },
        _isQvBereidingOpen(key) {
            return !!this.qvBereidState[key];
        },

        setTab(tab) {
            this.activeTab = tab;
        },

        toggleSearch() {
            this.isSearching = !this.isSearching;
            this.showSortPopover = false;
            if (this.isSearching) {
                this.$nextTick(() => this.$refs.searchInput.focus());
            } else {
                this.searchQuery = '';
            }
        },

        sort(field, dir) {
            this.sortField = field;
            this.sortDir = dir;
            this.showSortPopover = false;
        },

        sortColumn(field) {
            if (this.sortField === field) {
                this.sortDir = this.sortDir === 'asc' ? 'desc' : 'asc';
            } else {
                this.sortField = field;
                this.sortDir = 'asc';
            }
        },

        goTo(recipeId) {
            window.location.href = '/recipes/' + recipeId + '/';
        },

        openMenu(id) {
            this.openMenuId = this.openMenuId === id ? null : id;
        },

        closeMenu() {
            this.openMenuId = null;
            this.categoryMenuId = null;
        },

        openActionSheet(recipe) {
            this.asRecipe = recipe;
            this.asOpen = true;
        },

        closeActionSheet() {
            this.asOpen = false;
            this.asRecipe = null;
            this.asCategoryOpen = false;
        },

        _csrfToken() {
            return document.querySelector('[name=csrfmiddlewaretoken]')?.value
                || document.cookie.match(/csrftoken=([^;]+)/)?.[1] || '';
        },

        async openQuickView(recipeId) {
            this.closeMenu();
            // Quickview tijdelijk uit (7 dec 2026): hij rekent nog niet via de
            // rekenbron van v2.207.0 en toont dan verkeerde cijfers. Een klik gaat
            // meteen naar het receptscherm. Terug aanzetten: RECEPT_QUICKVIEW_AAN = true.
            if (!RECEPT_QUICKVIEW_AAN) { this.goTo(recipeId); return; }
            // Find index in filteredRecipes
            const idx = this.filteredRecipes.findIndex(r => r.id === recipeId);
            if (idx === -1) return;
            this.qvIndex = idx;
            this.qvLoading = true;
            this.qvOpen = true;

            try {
                const [detailRes, calcRes] = await Promise.all([
                    fetch('/recipes/api/recipes/' + recipeId + '/'),
                    fetch('/recipes/api/calculate/' + recipeId + '/?quantity=1'),
                ]);
                this.qvData = detailRes.ok ? await detailRes.json() : null;
                const calcData = calcRes.ok ? await calcRes.json() : null;
                this.qvCalc = (this.qvData && calcData) ? this._buildBereidingskaart(this.qvData, calcData) : null;
            } catch {
                this.qvData = null;
                this.qvCalc = null;
            }
            this.qvBlockState = { 'hoofddeeg': true };
            this.qvBereidState = {};
            this.qvLoading = false;
        },

        closeQuickView() {
            this.qvOpen = false;
            this.qvData = null;
            this.qvIndex = -1;
        },

        async qvNav(dir) {
            const newIdx = this.qvIndex + dir;
            if (newIdx < 0 || newIdx >= this.filteredRecipes.length) return;
            const recipe = this.filteredRecipes[newIdx];
            this.qvIndex = newIdx;
            this.qvLoading = true;

            try {
                const [detailRes, calcRes] = await Promise.all([
                    fetch('/recipes/api/recipes/' + recipe.id + '/'),
                    fetch('/recipes/api/calculate/' + recipe.id + '/?quantity=1'),
                ]);
                this.qvData = detailRes.ok ? await detailRes.json() : null;
                const calcData = calcRes.ok ? await calcRes.json() : null;
                this.qvCalc = (this.qvData && calcData) ? this._buildBereidingskaart(this.qvData, calcData) : null;
            } catch {
                this.qvData = null;
                this.qvCalc = null;
            }
            this.qvBlockState = { 'hoofddeeg': true };
            this.qvBereidState = {};
            this.qvLoading = false;
        },

        _formatGrams(g) {
            if (g == null) return '\u2014';
            const num = parseFloat(g);
            return Number.isInteger(num) ? num + 'g' : num.toFixed(1) + 'g';
        },

        _formatPct(p) {
            if (p == null) return '';
            const num = parseFloat(p);
            return Number.isInteger(num) ? num + '%' : num.toFixed(1) + '%';
        },

        _roleLabel(role) {
            const labels = {
                'voorbereiding': gettext('Voorbereiding'),
                'afwerking': gettext('Afwerking'),
                'hoofddeeg': gettext('Hoofddeeg'),
                'basisdeeg': gettext('Basisdeeg'),
            };
            return labels[role] || role || '';
        },

        _roleVar(blockType) {
            const vars = {
                'voorbereiding': 'prep',
                'hoofddeeg': 'main',
                'afwerking': 'finish',
                'basisdeeg': 'main',
            };
            return vars[blockType] || 'main';
        },

        /**
         * Gewicht in het snelpaneel, in de notatie van het receptscherm: altijd een komma.
         * Onder 20 g een decimaal (10,9 g), daarboven hele grammen (450 g), halven naar boven:
         * zelfde regel als sheets/recipe-detail/schermgram.js (dit is een gewoon script en kan
         * die module niet laden). Vanaf 1 kg in kilo's: 1,25 kg, vanaf 10 kg 12,0 kg.
         * Geen getal geeft een lege tekst. Het werkvel (Python format_weight) blijft zoals het is.
         */
        _formatWeight(grams) {
            const n = parseFloat(grams);
            if (grams == null || isNaN(n)) return '';
            const komma = (tekst) => String(tekst).replace('.', ',');
            const a = Math.abs(n);
            if (a >= 10000) return komma((n / 1000).toFixed(1)) + ' kg';
            if (a >= 1000) return komma((n / 1000).toFixed(2)) + ' kg';
            // + 1e-9: 10,85 is in binaire breuk 10,8499999...; halven gaan naar boven.
            const r = a < 20 ? Math.floor(a * 10 + 0.5 + 1e-9) / 10 : Math.floor(a + 0.5 + 1e-9);
            return komma(n < 0 && r !== 0 ? -r : r) + ' g';
        },

        _hexToRgb(hex) {
            const r = parseInt(hex.slice(1, 3), 16);
            const g = parseInt(hex.slice(3, 5), 16);
            const b = parseInt(hex.slice(5, 7), 16);
            return r + ', ' + g + ', ' + b;
        },

        _buildBereidingskaart(data, calcData) {
            const self = this;

            // Index calc components by recipe_id
            const calcById = {};
            for (const comp of (calcData.components || [])) {
                calcById[comp.recipe_id] = comp;
            }

            // Index detail components by child_recipe_id (for preparation_steps)
            const detailById = {};
            for (const comp of (data.components || [])) {
                detailById[comp.child_recipe_id] = comp;
            }

            // Helper: format a calc ingredient for display
            function fmtIng(ing) {
                return {
                    name: ing.ingredient_name,
                    weight: ing.grams,
                    formatted: self._formatWeight(ing.grams),
                    bakers_pct: ing.percentage || 0,
                };
            }

            // Helper: sum grams for a calc component
            function compTotal(comp) {
                return comp.ingredients.reduce((s, i) => s + i.grams, 0);
            }

            // Index composition percentages by parent-child pair
            const compPctMap = {};
            for (const comp of (data.components || [])) {
                compPctMap[data.id + '-' + comp.child_recipe_id] = comp.percentage;
            }
            for (const nested of (data.nested_compositions || [])) {
                compPctMap[nested.parent_recipe_id + '-' + nested.recipe_id] = nested.percentage;
            }

            // Build blocks by role from calc API
            const voorbereidingen = [];
            const afwerkingBlocks = [];
            let hoofddeegCalc = null;

            for (const comp of (calcData.components || [])) {
                const detail = detailById[comp.recipe_id];
                const prepSteps = detail?.preparation_steps || [];

                if (comp.role === 'voorbereiding') {
                    // Find child components nested under this voorbereiding
                    const childRefs = (calcData.components || [])
                        .filter(c => c.parent_recipe_id === comp.recipe_id)
                        .map(c => ({
                            name: c.recipe_name,
                            total_weight: compTotal(c),
                            comp_pct: compPctMap[comp.recipe_id + '-' + c.recipe_id] ?? null,
                        }));

                    voorbereidingen.push({
                        name: comp.recipe_name,
                        prep_time_hours: comp.prep_time_hours,
                        ingredients: comp.ingredients.map(fmtIng),
                        total_weight: compTotal(comp),
                        voordeeg_refs: childRefs,
                        preparation_steps: prepSteps,
                        roleColor: '#4e7a96',
                    });
                } else if (comp.role === 'afwerking' || comp.role === 'overig') {
                    afwerkingBlocks.push({
                        name: comp.recipe_name,
                        prep_time_hours: comp.prep_time_hours,
                        ingredients: comp.ingredients.map(fmtIng),
                        total_weight: compTotal(comp),
                        voordeeg_refs: [],
                        preparation_steps: prepSteps,
                        roleColor: '#7a6b8a',
                    });
                } else if (comp.role === 'basisdeeg') {
                    // Basisdeeg fills the hoofddeeg section (gold styling)
                    hoofddeegCalc = comp;
                } else {
                    // role=null (parent) or role='enkel' (simple) -> hoofddeeg
                    hoofddeegCalc = comp;
                }
            }

            // Sort voorbereidingen and afwerking by display_order from detail API
            const displayOrderById = {};
            for (const comp of (data.components || [])) {
                displayOrderById[comp.child_recipe_id] = comp.display_order ?? 999;
            }
            voorbereidingen.sort((a, b) => {
                const calcA = (calcData.components || []).find(c => c.recipe_name === a.name);
                const calcB = (calcData.components || []).find(c => c.recipe_name === b.name);
                const depthA = calcA ? (calcA.depth ?? 0) : 0;
                const depthB = calcB ? (calcB.depth ?? 0) : 0;
                if (depthA !== depthB) return depthB - depthA;
                const orderA = calcA ? (displayOrderById[calcA.recipe_id] ?? 999) : 999;
                const orderB = calcB ? (displayOrderById[calcB.recipe_id] ?? 999) : 999;
                return orderA - orderB;
            });
            afwerkingBlocks.sort((a, b) => {
                const calcA = (calcData.components || []).find(c => c.recipe_name === a.name);
                const calcB = (calcData.components || []).find(c => c.recipe_name === b.name);
                const orderA = calcA ? (displayOrderById[calcA.recipe_id] ?? 999) : 999;
                const orderB = calcB ? (displayOrderById[calcB.recipe_id] ?? 999) : 999;
                return orderA - orderB;
            });

            // Build voordeeg refs for hoofddeeg (direct voorbereiding children of root)
            const rootId = hoofddeegCalc ? hoofddeegCalc.recipe_id : null;
            const hoofddeegRefs = (calcData.components || [])
                .filter(c => c.parent_recipe_id === rootId && c.role === 'voorbereiding')
                .map(c => ({
                    name: c.recipe_name,
                    total_weight: compTotal(c),
                    comp_pct: compPctMap[rootId + '-' + c.recipe_id] ?? null,
                }));

            const hoofdIngredients = hoofddeegCalc ? hoofddeegCalc.ingredients.map(fmtIng) : [];
            const hoofddeeg = {
                name: data.name,
                ingredients: hoofdIngredients,
                total_weight: hoofdIngredients.reduce((s, i) => s + i.weight, 0),
                voordeeg_refs: hoofddeegRefs,
                preparation_steps: data.preparation_steps || [],
                roleColor: '#5a8a4a',
            };

            return {
                scaled: calcData.scaled !== false,
                totalDoughWeight: calcData.total_dough_weight,
                flourTotal: calcData.total_flour_weight,
                grandTotal: calcData.total_dough_weight,
                totals: calcData.totals_per_ingredient,
                // Het % per ingrediënt en het verlies komen van de server (R9d, slot 3).
                pcts: calcData.percentages_per_ingredient || {},
                lossWeight: calcData.loss_weight,
                pieceWeight: calcData.piece_weight,
                productionLoss: calcData.production_loss,
                bakeLoss: calcData.bake_loss,
                expectedYield: calcData.expected_yield,
                expectedYieldPerPiece: calcData.expected_yield_per_piece,
                quantity: calcData.quantity,
                nutritionPer100g: calcData.nutrition_per_100g || null,
                nutritionPerPiece: calcData.nutrition_per_piece || null,
                bereidingskaart: {
                    voorbereidingen,
                    hoofddeeg,
                    afwerking: afwerkingBlocks,
                },
            };
        },

        async changeCategory(recipeId, categoryId) {
            this.closeMenu();
            this.closeActionSheet();
            try {
                const response = await fetch('/recipes/api/recipes/' + recipeId + '/category/', {
                    method: 'POST',
                    headers: {
                        'X-CSRFToken': this._csrfToken(),
                        'Content-Type': 'application/json',
                    },
                    body: JSON.stringify({ category_id: categoryId }),
                });
                const data = await response.json();
                if (response.ok) {
                    const recipe = this.recipes.find(r => r.id === recipeId);
                    if (recipe) {
                        recipe.category_name = data.category_name;
                        recipe.category_color = data.category_color;
                    }
                    showToast('success', gettext('Categorie gewijzigd'));
                } else {
                    showToast('error', data.error || gettext('Categorie wijzigen mislukt'));
                }
            } catch {
                showToast('error', gettext('Categorie wijzigen mislukt'));
            }
        },

        // --- Allergeen-controle: ongecontroleerde ingredienten oplossen vanaf het ✗ ---

        async openAllergenPanel(recipe) {
            this.allergenRecipe = recipe;
            this.allergenList = [];
            this.allergenOpen = true;
            try {
                const resp = await fetch('/recipes/api/recipes/' + recipe.id + '/allergen-status/');
                if (!resp.ok) { showToast('error', gettext('Kon de allergeen-status niet ophalen')); return; }
                const data = await resp.json();
                this.allergenList = data.unconfirmed || [];
            } catch {
                showToast('error', gettext('Kon de allergeen-status niet ophalen'));
            }
        },

        closeAllergenPanel() {
            this.allergenOpen = false;
            this.allergenRecipe = null;
            this.allergenList = [];
        },

        async markOneAllergenFree(ing) {
            await this._markAllergenFree([ing.id]);
        },

        async markAllRemainingAllergenFree() {
            await this._markAllergenFree(this.allergenList.map(i => i.id));
        },

        async _markAllergenFree(ids) {
            if (!ids.length || this.allergenBusy) return;
            this.allergenBusy = true;
            try {
                const resp = await fetch('/recipes/api/ingredients/mark-allergen-free/', {
                    method: 'POST',
                    headers: { 'X-CSRFToken': this._csrfToken(), 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ingredient_ids: ids }),
                });
                const data = await resp.json();
                if (!resp.ok) { showToast('error', data.error || gettext('Markeren mislukt')); return; }
                // Verwijder de gemarkeerde regels uit de lijst.
                this.allergenList = this.allergenList.filter(i => !ids.includes(i.id));
                showToast('success', zin(ngettext(
                    '%(aantal)s ingredient als gecontroleerd allergeen-vrij gemarkeerd',
                    '%(aantal)s ingredienten als gecontroleerd allergeen-vrij gemarkeerd',
                    data.marked), { aantal: data.marked }));
                // Open recept: badge direct op groen zodra deze lijst leeg is.
                if (!this.allergenList.length && this.allergenRecipe) {
                    this.allergenRecipe.allergen_complete = this.allergenRecipe.allergen_total;
                }
                // Ingredienten zijn gedeeld: een vrij-markering kan ook ANDERE recepten
                // (subrecepten/recepten met hetzelfde ingredient) compleet maken - ververs hun badge.
                await this._refreshFlaggedBadges();
                if (!this.allergenList.length) this.closeAllergenPanel();
            } catch {
                showToast('error', gettext('Markeren mislukt'));
            } finally {
                this.allergenBusy = false;
            }
        },

        async _refreshFlaggedBadges() {
            const flagged = this.recipes.filter(
                r => r.allergen_total > 0 && r.allergen_complete < r.allergen_total
            );
            await Promise.all(flagged.map(async (r) => {
                try {
                    const resp = await fetch('/recipes/api/recipes/' + r.id + '/allergen-status/');
                    if (!resp.ok) return;
                    const data = await resp.json();
                    if (!(data.unconfirmed || []).length) {
                        r.allergen_complete = r.allergen_total; // alles gecontroleerd -> groen
                    }
                } catch {
                    /* stil: badge blijft staan, een page-refresh corrigeert */
                }
            }));
        },

        async duplicateRecipe(recipeId) {
            this.closeMenu();
            this.closeActionSheet();
            try {
                const response = await fetch('/recipes/api/recipes/' + recipeId + '/duplicate/', {
                    method: 'POST',
                    headers: { 'X-CSRFToken': this._csrfToken() },
                });
                const data = await response.json();
                if (response.ok) {
                    showToast('success', zin(gettext('“%(naam)s” aangemaakt'), { naam: data.name }));
                    window.location.href = data.redirect_url;
                } else {
                    showToast('error', data.error || gettext('Dupliceren mislukt'));
                }
            } catch (err) {
                showToast('error', gettext('Dupliceren mislukt'));
            }
        },

        confirmArchive(recipe) {
            this.closeMenu();
            this.closeActionSheet();
            showConfirm({
                title: gettext('Archiveren'),
                desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt archiveren?'), { naam: recipe.name }),
                confirmText: gettext('Archiveren'),
                danger: true,
                onConfirm: () => {
                    fetch('/recipes/api/recipes/' + recipe.id + '/archive/', {
                        method: 'POST',
                        headers: {
                            'X-CSRFToken': this._csrfToken(),
                            'Content-Type': 'application/json',
                        },
                    }).then(response => {
                        if (response.ok) {
                            this.recipes = this.recipes.filter(r => r.id !== recipe.id);
                            showToast('success', zin(gettext('“%(naam)s” gearchiveerd'), { naam: recipe.name }));
                        } else {
                            showToast('error', gettext('Archiveren mislukt'));
                        }
                    }).catch(() => {
                        showToast('error', gettext('Archiveren mislukt'));
                    });
                }
            });
        },
    }));
});
