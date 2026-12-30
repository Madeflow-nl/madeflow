// @ts-nocheck
/* reorder-drag mixin: sleep-herorden voor varianten + opties via de gedeelde
 * pointer-drag helper (dezelfde als producten-sorteren). Vervangt de oude
 * ▲▼-knoppen door een sleep-handvat. De helper meldt verschuivingen terug via
 * onMove(from, to); wij muteren de reactieve Alpine-array en persisteren de
 * nieuwe display_order op pointerup. Safari 14+ compatible.
 */

import { createPointerDrag } from '../products-list/pointer-drag.js';

var ReorderDragMixin = {
      initVariantDrag: function (listEl) {
        var self = this;
        createPointerDrag({
          list: listEl,
          handleSelector: '.sort-grip',
          rowSelector: '.pf-variant-row',
          keyAttr: 'data-sort-id',
          onMove: function (from, to) {
            self.variants.splice(to, 0, self.variants.splice(from, 1)[0]);
          },
          onEnd: function () { self._persistRowOrder(self.variants, false); }
        });
      },

      initOptionDrag: function (listEl) {
        var self = this;
        createPointerDrag({
          list: listEl,
          handleSelector: '.sort-grip',
          rowSelector: '.pf-option-row',
          keyAttr: 'data-sort-id',
          onMove: function (from, to) {
            self.options.splice(to, 0, self.options.splice(from, 1)[0]);
          },
          onEnd: function () { self._persistRowOrder(self.options, true); }
        });
      },

      /** PATCH display_order voor elke rij in de nieuwe volgorde (optimistisch). */
      _persistRowOrder: function (arr, isOption) {
        var self = this;
        var productId = this.product.id || this.productId;
        if (!productId) return;
        var token = this._csrfToken();
        arr.forEach(function (item, i) {
          if (!item.id) return;
          item.display_order = i;
          var url = isOption
            ? '/api/products/manage/' + productId + '/options/' + item.id + '/'
            : '/api/products/manage/' + item.id + '/';
          fetch(url, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
            credentials: 'same-origin',
            body: JSON.stringify({ display_order: i })
          });
        });
      },
};

export { ReorderDragMixin };
