// @ts-nocheck
/* categories mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { createPointerDrag } from './pointer-drag.js';

import { gettext, pgettext, zin } from './taal.js';

var CategoriesMixin = {
      fetchCategories: function () {
        var self = this;
        this.catLoading = true;
        fetch('/products/api/categories/', { credentials: 'same-origin' })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            // Respons is een envelope {categories, alles_order}; val terug op de
            // oude platte lijst voor robuustheid. De "Alle producten"-pseudo-rij
            // wordt op de opgeslagen alles_order-positie in de sleeplijst gezet.
            var cats = data.categories || data;
            var allesOrder = (data && data.alles_order != null) ? data.alles_order : 0;
            self.catItems = self._withAllesRow(cats, allesOrder);
            self.catLoaded = true;
            self.$nextTick(function () { self._initCatDrag(); });
          })
          .catch(function () {
            showToast('error', gettext('Categorieën laden mislukt'));
          })
          .finally(function () {
            self.catLoading = false;
          });
      },

      // Voeg de "Alle producten"-pseudo-rij op zijn opgeslagen positie in de
      // sleeplijst in. Pseudo-id 'all' = het token dat catSaveOrder terugstuurt.
      _withAllesRow: function (cats, allesOrder) {
        var list = cats.slice();
        var pos = Math.max(0, Math.min(allesOrder, list.length));
        list.splice(pos, 0, { id: 'all', is_alles: true, name: gettext('Alle producten') });
        return list;
      },

      // Aantal echte categorie\u00ebn (de Alles-pseudo-rij telt niet mee).
      catRealCount: function () {
        return this.catItems.filter(function (c) { return !c.is_alles; }).length;
      },

      _catVeldWaarde: function (cat, field) {
        if (field === 'name') return cat.name;
        if (field === 'zoektekst') return cat.zoektekst || '';
        return cat.ledger_category || '';
      },

      catStartEdit: function (cat, field) {
        this.catEditId = cat.id;
        this.catEditField = field;
        this.catEditValue = this._catVeldWaarde(cat, field);
        this.$nextTick(function () {
          var el = document.getElementById('cat-input-' + cat.id + '-' + field);
          if (el) { el.focus(); el.select(); }
        });
      },

      catSaveEdit: function (cat) {
        if (this.catEditId !== cat.id) return;
        var field = this.catEditField;
        var value = this.catEditValue.trim();

        if (field === 'name' && !value) {
          this.catEditId = null;
          this.catEditField = null;
          return;
        }

        var oldValue = this._catVeldWaarde(cat, field);
        if (value === oldValue) {
          this.catEditId = null;
          this.catEditField = null;
          return;
        }

        var body = {};
        if (field === 'name') body.name = value;
        else if (field === 'zoektekst') body.zoektekst = value;
        else body.ledger_category = value;

        var self = this;
        fetch('/products/api/categories/' + cat.id + '/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify(body)
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Save failed');
            return resp.json();
          })
          .then(function (data) {
            var idx = self.catItems.findIndex(function (c) { return c.id === cat.id; });
            if (idx !== -1) self.catItems[idx] = data;
            showToast('success', gettext('Categorie opgeslagen'));
          })
          .catch(function () {
            showToast('error', gettext('Opslaan mislukt'));
          })
          .finally(function () {
            self.catEditId = null;
            self.catEditField = null;
          });
      },

      catCancelEdit: function () {
        this.catEditId = null;
        this.catEditField = null;
      },

      catToggle: function (cat, field) {
        var body = {};
        body[field] = !cat[field];
        cat[field] = !cat[field];

        var self = this;
        fetch('/products/api/categories/' + cat.id + '/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify(body)
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Toggle failed');
            return resp.json();
          })
          .then(function (data) {
            var idx = self.catItems.findIndex(function (c) { return c.id === cat.id; });
            if (idx !== -1) self.catItems[idx] = data;
          })
          .catch(function () {
            cat[field] = !cat[field];
            showToast('error', gettext('Actie mislukt'));
          });
      },

      // Eén "Webshop"-toggle stuurt twee velden: het tabblad (show_in_webshop) en
      // het verbergen van de producten (hide_products_from_webshop, de geteste
      // alleen-kassa-machine). "Webshop uit" = categorie + producten weg uit de webshop.
      catToggleWebshop: function (cat) {
        var newVal = !cat.show_in_webshop;
        cat.show_in_webshop = newVal;
        cat.hide_products_from_webshop = !newVal;

        var self = this;
        fetch('/products/api/categories/' + cat.id + '/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ show_in_webshop: newVal, hide_products_from_webshop: !newVal })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Toggle failed');
            return resp.json();
          })
          .then(function (data) {
            var idx = self.catItems.findIndex(function (c) { return c.id === cat.id; });
            if (idx !== -1) self.catItems[idx] = data;
          })
          .catch(function () {
            cat.show_in_webshop = !newVal;
            cat.hide_products_from_webshop = newVal;
            showToast('error', gettext('Actie mislukt'));
          });
      },

      catDelete: function (cat) {
        if (cat.product_count > 0) return;
        var self = this;
        showConfirm({
          title: gettext('Categorie verwijderen'),
          desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt verwijderen?'), { naam: cat.name }),
          confirmText: pgettext('definitief verwijderen', 'Verwijderen'),
          danger: true,
          onConfirm: function () {
            fetch('/products/api/categories/' + cat.id + '/delete/', {
              method: 'DELETE',
              headers: { 'X-CSRFToken': self._csrfToken() },
              credentials: 'same-origin'
            })
              .then(function (resp) {
                if (resp.status === 409) {
                  showToast('error', gettext('Categorie heeft producten en kan niet verwijderd worden'));
                  return;
                }
                if (resp.status === 204) {
                  self.catItems = self.catItems.filter(function (c) { return c.id !== cat.id; });
                  showToast('success', gettext('Categorie verwijderd'));
                }
              })
              .catch(function () {
                showToast('error', gettext('Verwijderen mislukt'));
              });
          }
        });
      },

      catStartAdd: function () {
        this.catAdding = true;
        this.catNewName = '';
        var self = this;
        this.$nextTick(function () {
          if (self.$refs.catNewInput) self.$refs.catNewInput.focus();
        });
      },

      catSaveNew: function () {
        var name = this.catNewName.trim();
        if (!name) return;

        var self = this;
        fetch('/products/api/categories/create/', {
          method: 'POST',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ name: name })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Create failed');
            return resp.json();
          })
          .then(function (data) {
            self.catItems.push(data);
            self.catNewName = '';
            self.catAdding = false;
            showToast('success', zin(gettext('“%(naam)s” aangemaakt'), { naam: data.name }));
          })
          .catch(function () {
            showToast('error', gettext('Aanmaken mislukt'));
          });
      },

      catCancelNew: function () {
        this.catAdding = false;
        this.catNewName = '';
      },

      // ── Category Drag & Drop (gedeelde pointer-events helper) ──
      // Werkt op touch + muis. Save-flow (catSaveOrder) ongewijzigd.

      _initCatDrag: function () {
        if (this._catDrag) return; // tbody persisteert; één binding volstaat
        var listEl = this.$refs.catList;
        if (!listEl) return;
        var self = this;
        this._catDrag = createPointerDrag({
          list: listEl,
          handleSelector: '.cat-drag-handle',
          rowSelector: '.cat-row[data-cat-id]',
          keyAttr: 'data-cat-id',
          onStart: function (key) { self._onCatDragStart(key); },
          onMove: function (from, to) { self._onCatDragMove(from, to); },
          onEnd: function () { self._onCatDragEnd(); }
        });
      },

      _onCatDragStart: function (key) {
        this.catDragId = (key === 'all') ? 'all' : parseInt(key, 10);
        this._catBeforeDrag = this.catItems.slice();
      },

      _onCatDragMove: function (from, to) {
        if (from === to || from < 0 || to < 0) return;
        var moved = this.catItems.splice(from, 1)[0];
        this.catItems.splice(to, 0, moved);
      },

      _onCatDragEnd: function () {
        this.catDragId = null;
        var before = this._catBeforeDrag || [];
        this._catBeforeDrag = null;
        var changed = this.catItems.some(function (c, i) {
          return !before[i] || before[i].id !== c.id;
        });
        if (!changed) return;
        for (var i = 0; i < this.catItems.length; i++) {
          this.catItems[i].display_order = i;
        }
        this.catSaveOrder(before);
      },

      catSaveOrder: function (oldOrder) {
        // De pseudo-rij gaat als "all"-token mee; de backend schrijft die positie
        // naar Tenant.webshop_alles_order op de gedeelde volgorde-schaal.
        var ids = this.catItems.map(function (c) { return c.is_alles ? 'all' : c.id; });
        var self = this;
        fetch('/products/api/categories/reorder/', {
          method: 'POST',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ order: ids })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Reorder failed');
          })
          .catch(function () {
            if (oldOrder) self.catItems = oldOrder;
            showToast('error', gettext('Volgorde opslaan mislukt'));
          });
      },
};

export { CategoriesMixin };
