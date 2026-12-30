// @ts-nocheck
/**
 * Alpine.data mount for the productsList component.
 *
 * Composes initial state (incl. native getters voor computed properties)
 * met 9 method-mixins. Bundled door esbuild naar
 * static/js/products-list.bundle.js (Safari 14 target).
 *
 * Loaded by templates/backoffice/products/list.html.
 *
 * Safari 14+ compatible.
 */

import { initialProductsListState } from './state.js';
import { InitMixin } from './init.js';
import { UiMixin } from './ui.js';
import { SelectionMixin } from './selection.js';
import { MenuMixin } from './menu.js';
import { QuickviewMixin } from './quickview.js';
import { KebabMixin } from './kebab.js';
import { BulkMixin } from './bulk.js';
import { CategoriesMixin } from './categories.js';
import { ProductSortMixin } from './product-sort.js';
import { HelpersMixin } from './helpers.js';

document.addEventListener('alpine:init', function () {
    Alpine.data('productList', function () {
        var state = initialProductsListState();
        return Object.assign(
            state,
            InitMixin,
            UiMixin,
            SelectionMixin,
            MenuMixin,
            QuickviewMixin,
            KebabMixin,
            BulkMixin,
            CategoriesMixin,
            ProductSortMixin,
            HelpersMixin
        );
    });
});
