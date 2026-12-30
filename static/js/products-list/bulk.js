// @ts-nocheck
/* bulk mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { gettext, zin } from './taal.js';

var BulkMixin = {
      bulkActivate: function () {
        this._bulkAction(this.selectedIds, function (id, token) {
          return fetch('/api/products/manage/' + id + '/', {
            method: 'PATCH',
            headers: {
              'X-CSRFToken': token,
              'Content-Type': 'application/json'
            },
            credentials: 'same-origin',
            body: JSON.stringify({ is_active: true })
          });
        }, gettext('Producten geactiveerd'));
      },

      bulkDeactivate: function () {
        this._bulkAction(this.selectedIds, function (id, token) {
          return fetch('/api/products/manage/' + id + '/', {
            method: 'PATCH',
            headers: {
              'X-CSRFToken': token,
              'Content-Type': 'application/json'
            },
            credentials: 'same-origin',
            body: JSON.stringify({ is_active: false })
          });
        }, gettext('Producten gedeactiveerd'));
      },

      bulkArchive: function () {
        var self = this;
        var ids = this.selectedIds.slice();
        showConfirm({
          title: gettext('Archiveren'),
          desc: zin(gettext('%(aantal)s product(en) archiveren?'), { aantal: ids.length }),
          confirmText: gettext('Archiveren'),
          danger: true,
          onConfirm: function () {
            self._bulkAction(ids, function (id, token) {
              return fetch('/api/products/manage/' + id + '/archive/', {
                method: 'POST',
                headers: { 'X-CSRFToken': token },
                credentials: 'same-origin'
              });
            }, gettext('Producten gearchiveerd'));
          }
        });
      },

      bulkWebshop: function (show) {
        var self = this;
        var token = this._csrfToken();
        Promise.all(this.selectedIds.map(function (id) {
          return fetch('/api/products/manage/' + id + '/webshop/', {
            method: 'PATCH',
            headers: {
              'X-CSRFToken': token,
              'Content-Type': 'application/json'
            },
            credentials: 'same-origin',
            body: JSON.stringify({ show: show })
          });
        }))
          .then(function () {
            showToast('success', show ? gettext('Producten zichtbaar in webshop') : gettext('Producten verborgen uit webshop'));
            self.selectedIds = [];
            self.fetchProducts();
          })
          .catch(function () {
            showToast('error', gettext('Webshop toggle mislukt'));
          });
      },

      bulkAddCategory: function (categoryId) {
        var self = this;
        var token = this._csrfToken();
        var updates = this.selectedIds.map(function (id) {
          var product = self.products.find(function (p) { return p.id === id; });
          var currentIds = (product && product.category_ids) ? product.category_ids.slice() : [];
          if (currentIds.indexOf(categoryId) === -1) {
            currentIds.push(categoryId);
          }
          return fetch('/api/products/manage/' + id + '/', {
            method: 'PATCH',
            headers: {
              'X-CSRFToken': token,
              'Content-Type': 'application/json'
            },
            credentials: 'same-origin',
            body: JSON.stringify({ category_ids: currentIds })
          });
        });
        Promise.all(updates)
          .then(function () {
            var cat = self.categories.find(function (c) { return c.id === categoryId; });
            showToast('success', zin(gettext('%(naam)s toegevoegd'), { naam: cat ? cat.name : gettext('Categorie') }));
            self.selectedIds = [];
            self.showBulkCategory = false;
            self.fetchProducts();
          })
          .catch(function () {
            showToast('error', gettext('Categorie toevoegen mislukt'));
          });
      },

      _bulkAction: function (ids, actionFn, successMsg) {
        var self = this;
        var token = this._csrfToken();
        Promise.all(ids.map(function (id) { return actionFn(id, token); }))
          .then(function () {
            showToast('success', successMsg);
            self.selectedIds = [];
            self.fetchProducts();
          })
          .catch(function () {
            showToast('error', gettext('Bulk actie mislukt'));
          });
      },
};

export { BulkMixin };
