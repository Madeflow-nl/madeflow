// @ts-nocheck
/**
 * product-sort mixin: het per-categorie sleep-paneel voor de webshop-volgorde.
 *
 * Opent een slide-over met de webshop-zichtbare producten van een categorie en
 * laat ze slepen via de generieke pointer-drag helper (touch + muis). Tijdens
 * het slepen schuiven de rijen reactief mee ("rijen maken ruimte"): de helper
 * meldt verschuivingen, de mixin herordent `sortProducts`, Alpine rendert. Op
 * loslaten wordt de nieuwe volgorde één keer opgeslagen via het reorder-endpoint
 * (optimistisch; bij een fout terug naar de staat vóór de drag).
 *
 * Backend: COMMIT_3 (GET lijst + POST reorder).
 * Safari 14+ compatible.
 */

import { gettext } from './taal.js';


import { createPointerDrag } from './pointer-drag.js';

var ProductSortMixin = {
    openSortPanel: function (cat) {
        this.sortCatId = cat.id;
        this.sortCatName = cat.name;
        this.sortProducts = [];
        this.sortDragId = null;
        this.sortPanelOpen = true;
        this.fetchSortProducts();
    },

    // Alles-modus: sortCatId === null is de mode-flag (geen apart state-veld).
    openSortPanelAll: function () {
        this.sortCatId = null;
        this.sortCatName = '';
        this.sortProducts = [];
        this.sortDragId = null;
        this.sortPanelOpen = true;
        this.fetchSortProducts();
    },

    closeSortPanel: function () {
        this.sortPanelOpen = false;
    },

    // URL kiest op mode: globaal (Alles) bij sortCatId === null, anders per-categorie.
    _sortListUrl: function () {
        return this.sortCatId === null
            ? '/products/api/products/webshop-order/'
            : '/products/api/categories/' + this.sortCatId + '/products/';
    },

    _sortReorderUrl: function () {
        return this.sortCatId === null
            ? '/products/api/products/webshop-order/reorder/'
            : '/products/api/categories/' + this.sortCatId + '/products/reorder/';
    },

    fetchSortProducts: function () {
        var self = this;
        this.sortLoading = true;
        fetch(this._sortListUrl(), {
            credentials: 'same-origin'
        })
            .then(function (resp) {
                if (!resp.ok) throw new Error('load failed');
                return resp.json();
            })
            .then(function (data) {
                self.sortProducts = data;
                self.$nextTick(function () { self._initSortDrag(); });
            })
            .catch(function () {
                showToast('error', gettext('Producten laden mislukt'));
            })
            .finally(function () {
                self.sortLoading = false;
            });
    },

    _initSortDrag: function () {
        if (this._sortDrag) return; // container persisteert; één binding volstaat
        var listEl = this.$refs.sortList;
        if (!listEl) return;
        var self = this;
        this._sortDrag = createPointerDrag({
            list: listEl,
            handleSelector: '.sort-grip',
            rowSelector: '.sort-row',
            keyAttr: 'data-sort-id',
            onStart: function (key) { self._onSortDragStart(key); },
            onMove: function (from, to) { self._onSortDragMove(from, to); },
            onEnd: function () { self._onSortDragEnd(); }
        });
    },

    _onSortDragStart: function (key) {
        this.sortDragId = parseInt(key, 10);
        this._sortBeforeDrag = this.sortProducts.slice();
    },

    _onSortDragMove: function (from, to) {
        if (from === to || from < 0 || to < 0) return;
        var moved = this.sortProducts.splice(from, 1)[0];
        this.sortProducts.splice(to, 0, moved);
    },

    _onSortDragEnd: function () {
        this.sortDragId = null;
        var before = this._sortBeforeDrag || [];
        this._sortBeforeDrag = null;
        var changed = this.sortProducts.some(function (p, i) {
            return !before[i] || before[i].id !== p.id;
        });
        if (changed) this._saveSortOrder(before);
    },

    _saveSortOrder: function (before) {
        var ids = this.sortProducts.map(function (p) { return p.id; });
        var self = this;
        var seq = ++this._sortSeq; // laatste reorder wint
        this.sortSaving = true;
        fetch(this._sortReorderUrl(), {
            method: 'POST',
            headers: {
                'X-CSRFToken': this._csrfToken(),
                'Content-Type': 'application/json'
            },
            credentials: 'same-origin',
            body: JSON.stringify({ ids: ids })
        })
            .then(function (resp) {
                if (!resp.ok) throw new Error('reorder failed');
                if (self._sortSeq === seq) self._flashSortSaved();
            })
            .catch(function () {
                if (self._sortSeq === seq) {
                    self.sortProducts = before;
                    showToast('error', gettext('Opslaan mislukt, probeer opnieuw'));
                }
            })
            .finally(function () {
                if (self._sortSeq === seq) self.sortSaving = false;
            });
    },

    _flashSortSaved: function () {
        var self = this;
        this.sortSavedFlash = true;
        clearTimeout(this._sortSavedTimer);
        this._sortSavedTimer = setTimeout(function () {
            self.sortSavedFlash = false;
        }, 1400);
    },
};

export { ProductSortMixin };
