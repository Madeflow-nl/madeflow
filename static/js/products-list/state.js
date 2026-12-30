// @ts-nocheck
/**
 * Initial reactive state + computed getters for productsList Alpine component.
 *
 * Getters MOETEN hier blijven (niet via Object.assign mergen) want
 * Object.assign() leest via [[Get]] en zou getters tot reguliere values
 * transformeren. Door ze in de state-factory return-object te zetten
 * blijven ze native getters; mixin-merges via Object.assign behouden ze.
 *
 * Safari 14+ compatible.
 */

import { gettext, zin } from './taal.js';

function initialProductsListState() {
    return {
        // Data
        products: [],
        categories: [],

        // Filter / tab state
        tab: 'active',
        search: '',
        sortField: 'name',
        sortDir: 'asc',

        // UI state
        loading: false,
        isSearching: false,
        showSortPopover: false,
        showBulkCategory: false,
        openMenuId: null,

        // Selection
        selectedIds: [],

        // Variant expand
        expandedParents: [],

        // Action sheet (mobile)
        asOpen: false,
        asProduct: null,

        // Dupliceren-modal
        showDuplicate: false,
        dupProduct: null,
        dupName: '',
        dupCopyPrices: true,
        dupCopyCategories: true,
        dupCopyRecipe: false,
        dupZichtbaar: false,

        // QuickView
        qvOpen: false,
        qvData: null,
        qvIndex: -1,

        // QuickView availability
        qvAvailMode: 'always',
        qvSeasonDays: false,

        // QuickView voorraad. voorraadActief = de bakkerij-brede schakelaar (tab
        // Recepturen); staat die uit, dan blijft de rij weg. qvVoorraadStand is het
        // invoerveld; de stand ernaast komt altijd van de server.
        voorraadActief: false,
        qvVoorraadStand: null,

        // QuickView changelog (lazy)
        qvChangelog: [],
        qvChangelogOpen: false,
        qvChangelogLoaded: false,

        // Weetje state
        weetje: null,

        // Search debounce
        _searchTimeout: null,
        _keyHandler: null,

        // Category management
        catItems: [],
        catLoading: false,
        catLoaded: false,
        catEditId: null,
        catEditField: null,
        catEditValue: '',
        catNewName: '',
        catAdding: false,
        catDragId: null,
        _catDrag: null,
        _catBeforeDrag: null,

        // Producten sorteren (per-categorie sleep-paneel)
        sortPanelOpen: false,
        sortCatId: null,
        sortCatName: '',
        sortProducts: [],
        sortLoading: false,
        sortSaving: false,
        sortSavedFlash: false,
        sortDragId: null,
        _sortDrag: null,
        _sortBeforeDrag: null,
        _sortSeq: 0,
        _sortSavedTimer: null,

        // ── Computed: filtered + sorted products ─────────────
        get filteredProducts() {
            var results = this.products.slice();
            if (this.sortField) {
                var field = this.sortField;
                var dir = this.sortDir;
                var self = this;
                results.sort(function (a, b) {
                    var cmp = 0;
                    if (field === 'name') {
                        cmp = a.name.localeCompare(b.name, 'nl');
                    } else if (field === 'category') {
                        cmp = (self._categoryName(a) || '').localeCompare(self._categoryName(b) || '', 'nl');
                    } else if (field === 'price') {
                        cmp = (self._defaultPriceNum(a) || 0) - (self._defaultPriceNum(b) || 0);
                    } else if (field === 'variants') {
                        var aLen = (a.variants || []).length;
                        var bLen = (b.variants || []).length;
                        cmp = aLen - bLen;
                    } else if (field === 'status') {
                        cmp = self._statusRank(a) - self._statusRank(b);
                    }
                    return dir === 'desc' ? -cmp : cmp;
                });
            }
            return results;
        },

        // ── Computed: table rows (parents + expanded variants) ──
        get tableRows() {
            var rows = [];
            var self = this;
            this.filteredProducts.forEach(function (product) {
                rows.push({ type: 'parent', product: product });
                if (product.variants && product.variants.length > 0 && self.isExpanded(product.id)) {
                    product.variants.forEach(function (variant) {
                        rows.push({ type: 'variant', product: variant, parentId: product.id });
                    });
                }
            });
            return rows;
        },

        // ── Selection count ─────────────────────────────────
        get selectedCount() {
            return this.selectedIds.length;
        },

        // ── QuickView counters ──────────────────────────────
        get qvCounter() {
            return zin(gettext('%(nummer)s van %(totaal)s'), { nummer: this.qvIndex + 1, totaal: this.filteredProducts.length });
        },
        get qvHasPrev() {
            return this.qvIndex > 0;
        },
        get qvHasNext() {
            return this.qvIndex < this.filteredProducts.length - 1;
        },
    };
}

export { initialProductsListState };
