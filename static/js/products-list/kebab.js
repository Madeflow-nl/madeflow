// @ts-nocheck
/* kebab mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { gettext, zin } from './taal.js';

var KebabMixin = {
      // Dupliceren: eerst de modal met alle opties (productowner 10 dec 2026, "6b"); een kopie is een
      // concept tot de bakker hem direct zichtbaar maakt.
      duplicateProduct: function (product) {
        this.closeMenu();
        this.closeActionSheet();
        this.dupProduct = product;
        this.dupName = zin(gettext('%(naam)s (kopie)'), { naam: product.name });
        this.dupCopyPrices = true;
        this.dupCopyCategories = true;
        this.dupCopyRecipe = false;
        this.dupZichtbaar = false;
        this.showDuplicate = true;
      },

      closeDuplicate: function () {
        this.showDuplicate = false;
        this.dupProduct = null;
      },

      confirmDuplicate: function () {
        var self = this;
        var product = this.dupProduct;
        if (!product) return;
        fetch('/api/products/manage/' + product.id + '/duplicate/', {
          method: 'POST',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({
            name: this.dupName,
            copy_prices: this.dupCopyPrices,
            copy_categories: this.dupCopyCategories,
            copy_recipe: this.dupCopyRecipe,
            zichtbaar: this.dupZichtbaar
          })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Failed');
            return resp.json();
          })
          .then(function (data) {
            showToast('success', zin(gettext('“%(naam)s” aangemaakt'), { naam: data.name }));
            self.closeDuplicate();
            self.fetchProducts();
          })
          .catch(function () {
            showToast('error', gettext('Dupliceren mislukt'));
          });
      },

      toggleActive: function (product) {
        var self = this;
        this.closeMenu();
        this.closeActionSheet();
        fetch('/api/products/manage/' + product.id + '/toggle/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ field: 'is_active' })
        })
          .then(function (resp) {
            if (resp.ok) {
              showToast('success', zin(product.is_active ? gettext('%(naam)s gedeactiveerd') : gettext('%(naam)s geactiveerd'), { naam: product.name }));
              self.fetchProducts();
            }
          })
          .catch(function () {
            showToast('error', gettext('Actie mislukt'));
          });
      },

      confirmArchive: function (product) {
        var self = this;
        this.closeMenu();
        this.closeActionSheet();
        showConfirm({
          title: gettext('Archiveren'),
          desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt archiveren?'), { naam: product.name }),
          confirmText: gettext('Archiveren'),
          danger: true,
          onConfirm: function () {
            fetch('/api/products/manage/' + product.id + '/archive/', {
              method: 'POST',
              headers: { 'X-CSRFToken': self._csrfToken() },
              credentials: 'same-origin'
            })
              .then(function (resp) {
                if (resp.ok) {
                  showToast('success', zin(gettext('%(naam)s gearchiveerd'), { naam: product.name }));
                  self.fetchProducts();
                }
              })
              .catch(function () {
                showToast('error', gettext('Archiveren mislukt'));
              });
          }
        });
      },

      restoreProduct: function (product) {
        var self = this;
        this.closeMenu();
        this.closeActionSheet();
        fetch('/api/products/manage/' + product.id + '/restore/', {
          method: 'POST',
          headers: { 'X-CSRFToken': self._csrfToken() },
          credentials: 'same-origin'
        })
          .then(function (resp) {
            if (resp.ok) {
              showToast('success', zin(gettext('%(naam)s hersteld'), { naam: product.name }));
              self.fetchProducts();
            }
          })
          .catch(function () {
            showToast('error', gettext('Herstellen mislukt'));
          });
      },
};

export { KebabMixin };
