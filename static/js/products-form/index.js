// @ts-nocheck
/**
 * Alpine.data mount for the productForm component.
 *
 * Composes initial state with mixin-files for each feature-area. Pattern
 * gespiegeld van static/js/sheets/recipe-wizard/index.js. Bundled door
 * esbuild naar static/js/products-form.bundle.js (Safari 14 target).
 *
 * Loaded by templates/backoffice/products/form.html.
 *
 * Safari 14+ compatible.
 */

import { initialProductFormState } from './state.js';
import { InitMixin } from './init.js';
import { SaveMixin } from './save.js';
import { ImageMixin } from './image.js';
import { RecipeMixin } from './recipe.js';
import { AllergensMixin } from './allergens.js';
import { FieldsMixin } from './fields.js';
import { VariantsMixin } from './variants.js';
import { VariantPricesMixin } from './variant-prices.js';
import { OptionsMixin } from './options.js';
import { ReorderDragMixin } from './reorder-drag.js';
import { BtwMixin } from './btw.js';
import { ChangelogMixin } from './changelog.js';
import { DialogsMixin } from './dialogs.js';
import { HelpersMixin } from './helpers.js';

document.addEventListener('alpine:init', function () {
    Alpine.data('productForm', function () {
        var state = initialProductFormState();
        return Object.assign(
            state,
            InitMixin,
            SaveMixin,
            ImageMixin,
            RecipeMixin,
            AllergensMixin,
            FieldsMixin,
            VariantsMixin,
            VariantPricesMixin,
            OptionsMixin,
            ReorderDragMixin,
            BtwMixin,
            ChangelogMixin,
            DialogsMixin,
            HelpersMixin
        );
    });
});
