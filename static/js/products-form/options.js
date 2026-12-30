// @ts-nocheck
/* options mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext, pgettext, zin } from './taal.js';

var OptionsMixin = {
      /** Klap alle prijs/bewerk-blokken (optie + variant + toevoeg-formulieren)
       *  dicht, zodat er nooit meer dan één tegelijk open staat (overzicht). */
      _collapseBlocks: function () {
        this.editingOptionId = null;
        this.optionPriceRows = [];
        this.editingVariantId = null;
        this.variantPriceRows = [];
        this.showOptionAdd = false;
        this.showVariantAdd = false;
      },

      openOptionAdd: function () {
        this._collapseBlocks();
        this.showOptionAdd = true;
        this.newOption = { name: '', price_adjustment: '0,00' };
      },

      cancelOptionAdd: function () {
        this.showOptionAdd = false;
      },

      saveOption: function () {
        if (!this.newOption.name.trim()) {
          showToast('error', gettext('Optie naam is verplicht'));
          return;
        }
        var self = this;
        var productId = this.product.id || this.productId;
        if (!productId) {
          showToast('error', gettext('Sla het product eerst op'));
          return;
        }
        var priceAdj = this.newOption.price_adjustment.replace(',', '.');

        fetch('/api/products/manage/' + productId + '/options/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify({
            name: this.newOption.name,
            price_adjustment: priceAdj,
            is_active: true,
            display_order: this.options.length
          })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Failed');
            return resp.json();
          })
          .then(function (data) {
            // Bereken de incl-variant net als init.js bij het hydrateren van
            // bestaande opties; zonder dit toont de zojuist toegevoegde regel
            // '+ € undefined incl' tot een refresh.
            var excl = parseFloat(data.price_adjustment) || 0;
            var rate = self.btwRate;
            var incl = Math.round(excl * (1 + rate) * 100) / 100;
            self.options.push({
              id: data.id,
              name: data.name,
              price_adjustment: self._formatDecimal(data.price_adjustment),
              price_adjustment_incl: incl.toFixed(2).replace('.', ','),
              is_active: data.is_active,
              display_order: data.display_order
            });
            self.showOptionAdd = false;
            showToast('success', gettext('Optie toegevoegd'));
          })
          .catch(function () {
            showToast('error', gettext('Optie toevoegen mislukt'));
          });
      },

      toggleOptionActive: function (opt) {
        var self = this;
        var productId = this.product.id || this.productId;
        fetch('/api/products/manage/' + productId + '/options/' + opt.id + '/', {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify({ is_active: !opt.is_active })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Failed');
            return resp.json();
          })
          .then(function (data) {
            opt.is_active = data.is_active;
          })
          .catch(function () {
            showToast('error', gettext('Status wijzigen mislukt'));
          });
      },

      confirmDeleteOption: function (idx) {
        var self = this;
        var opt = this.options[idx];
        showConfirm({
          title: gettext('Optie verwijderen'),
          desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt verwijderen?'), { naam: opt.name }),
          confirmText: pgettext('definitief verwijderen', 'Verwijderen'),
          danger: true,
          onConfirm: function () {
            if (!opt.id) {
              self.options.splice(idx, 1);
              showToast('success', gettext('Optie verwijderd'));
              return;
            }
            var productId = self.product.id || self.productId;
            fetch('/api/products/manage/' + productId + '/options/' + opt.id + '/', {
              method: 'DELETE',
              headers: { 'X-CSRFToken': self._csrfToken() },
              credentials: 'same-origin'
            })
              .then(function (resp) {
                if (resp.ok || resp.status === 204) {
                  self.options.splice(idx, 1);
                  showToast('success', gettext('Optie verwijderd'));
                }
              })
              .catch(function () {
                showToast('error', gettext('Verwijderen mislukt'));
              });
          }
        });
      },

      moveOption: function (idx, dir) {
        var newIdx = idx + dir;
        if (newIdx < 0 || newIdx >= this.options.length) return;
        var temp = this.options[idx];
        this.options.splice(idx, 1);
        this.options.splice(newIdx, 0, temp);

        // Persist new order to API
        var self = this;
        var productId = this.product.id || this.productId;
        if (!productId) return;
        this.options.forEach(function (o, i) {
          if (o.id) {
            fetch('/api/products/manage/' + productId + '/options/' + o.id + '/', {
              method: 'PATCH',
              headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': self._csrfToken()
              },
              credentials: 'same-origin',
              body: JSON.stringify({ display_order: i })
            });
          }
        });
      },

      // ── Prijzen per prijscategorie (COMMIT_6) ───────────────
      // Spiegelt de variant-prijs-editor: klap open per optie, laad de matrix
      // uit de category-prices API, sync incl/excl per cel, post terug.

      _optionPriceUrl: function (optionId) {
        var productId = this.product.id || this.productId;
        return '/api/products/manage/' + productId + '/options/' + optionId + '/category-prices/';
      },

      /** Map de API-matrix naar bewerkbare rijen. Elke categorie toont altijd het
       *  effectieve bedrag in het vak (komma-notatie), geen lege velden en geen
       *  verstopte terugval: een categorie zonder eigen rij krijgt het
       *  standaardbedrag ingevuld. Wat in het vak staat, is wat de klant betaalt. */
      _buildOptionPriceRows: function (categories) {
        return (categories || []).map(function (c) {
          return {
            category: c.category,
            category_name: c.category_name,
            display_incl_vat: c.display_incl_vat,
            is_available: c.is_available,
            price_incl: String(c.price_incl || '0').replace('.', ','),
            price_excl: String(c.price_excl || '0').replace('.', ',')
          };
        });
      },

      openOptionPrices: function (opt) {
        if (!opt.id) {
          showToast('error', gettext('Sla het product eerst op'));
          return;
        }
        this._collapseBlocks();
        var self = this;
        fetch(this._optionPriceUrl(opt.id), { credentials: 'same-origin' })
          .then(function (resp) {
            if (!resp.ok) throw new Error('load');
            return resp.json();
          })
          .then(function (data) {
            self.editingOptionId = opt.id;
            self.optionPriceRows = self._buildOptionPriceRows(data.categories);
          })
          .catch(function () {
            showToast('error', gettext('Optieprijzen laden mislukt'));
          });
      },

      cancelOptionPrices: function () {
        this.editingOptionId = null;
        this.optionPriceRows = [];
      },

      optionPriceCalcFromIncl: function (idx) {
        // Werk alleen het andere veld bij (komma-notatie); laat het getypte
        // incl-veld ongemoeid zodat typen niet onderbroken wordt.
        var row = this.optionPriceRows[idx];
        var rate = this.btwRate;
        var incl = parseFloat(String(row.price_incl || '').replace(',', '.')) || 0;
        var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
        row.price_excl = excl.toFixed(2).replace('.', ',');
      },

      optionPriceCalcFromExcl: function (idx) {
        var row = this.optionPriceRows[idx];
        var rate = this.btwRate;
        var excl = parseFloat(String(row.price_excl || '').replace(',', '.')) || 0;
        var incl = Math.round(excl * (1 + rate) * 100) / 100;
        row.price_incl = incl.toFixed(2).replace('.', ',');
      },

      /** Rijen voor de PUT: een rij telt mee als er een bedrag is OF de categorie
       *  expliciet uit staat. Leeg + beschikbaar = B1-terugval (geen rij). */
      _buildOptionPricePayload: function () {
        var entries = [];
        this.optionPriceRows.forEach(function (row) {
          var raw = String(row.price_excl || '').replace(',', '.');
          var hasValue = raw !== '' && !isNaN(parseFloat(raw));
          if (!hasValue && row.is_available) return;
          entries.push({
            category: row.category,
            price_excl: hasValue ? raw : '0',
            is_available: row.is_available
          });
        });
        return entries;
      },

      saveOptionPrices: function () {
        var self = this;
        var id = this.editingOptionId;
        if (!id) return;
        this.savingOptionPrices = true;
        fetch(this._optionPriceUrl(id), {
          method: 'PUT',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify({ rows: this._buildOptionPricePayload() })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('save');
            return resp.json();
          })
          .then(function () {
            self.editingOptionId = null;
            self.optionPriceRows = [];
            showToast('success', gettext('Optieprijzen opgeslagen'));
          })
          .catch(function () {
            showToast('error', gettext('Optieprijzen opslaan mislukt'));
          })
          .finally(function () {
            self.savingOptionPrices = false;
          });
      },
};

export { OptionsMixin };
