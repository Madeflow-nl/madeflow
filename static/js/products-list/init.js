// @ts-nocheck
/* init mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { gettext } from './taal.js';

var InitMixin = {
      init: function () {
        var catEl = document.getElementById('categories-data');
        if (catEl) {
          this.categories = JSON.parse(catEl.textContent);
        }

        var voorraadEl = document.getElementById('voorraad-actief-data');
        if (voorraadEl) {
          this.voorraadActief = JSON.parse(voorraadEl.textContent);
        }

        // URL hash sync
        var hash = window.location.hash.replace('#', '');
        if (['inactive', 'archived', 'categorieen', 'keuzelijsten'].indexOf(hash) !== -1) {
          this.tab = hash;
        }

        // Fetch data based on active tab
        this.fetchCategories();
        if (this.tab === 'keuzelijsten') {
          this.$nextTick(function () { window.dispatchEvent(new CustomEvent('keuzelijsten-open')); });
        } else if (this.tab !== 'categorieen') {
          this.fetchProducts();
        }

        // Weetje rotation
        var weetjeSelf = this;
        loadWeetje().then(function (w) { weetjeSelf.weetje = w; });

        // Keyboard shortcuts
        var self = this;
        this._keyHandler = function (e) {
          if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA') return;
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

      // ── Fetch products from API ──────────────────────────

      fetchProducts: function () {
        var self = this;
        this.loading = true;
        var params = new URLSearchParams({ tab: this.tab });
        if (this.search) params.set('q', this.search);

        fetch('/api/products/manage/?' + params.toString(), {
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            self.products = data;
          })
          .catch(function () {
            showToast('error', gettext('Producten laden mislukt'));
          })
          .finally(function () {
            self.loading = false;
          });
      },
};

export { InitMixin };
