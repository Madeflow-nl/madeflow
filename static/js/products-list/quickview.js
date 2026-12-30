// @ts-nocheck
/* quickview mixin (PLAN_FRONTEND_GODFILES COMMIT_18) */

import { gettext, zin, weekdagKort } from './taal.js';

var QuickviewMixin = {
      openQuickView: function (productId) {
        this.closeMenu();
        var idx = this.filteredProducts.findIndex(function (p) {
          return p.id === productId;
        });
        if (idx === -1) return;
        this.qvIndex = idx;
        this.qvData = this.filteredProducts[idx];
        this.qvSeasonDays = !!(this.qvData.available_days && this.qvData.available_days.length > 0);
        this.qvVoorraadStand = this.qvData.voorraad_totaal;
        this._initQvAvailMode();
        this.qvOpen = true;
        this._resetChangelog();
      },

      closeQuickView: function () {
        this.qvOpen = false;
        this.qvData = null;
        this.qvIndex = -1;
        this.qvSeasonDays = false;
        this._resetChangelog();
      },

      qvNav: function (dir) {
        var newIdx = this.qvIndex + dir;
        if (newIdx < 0 || newIdx >= this.filteredProducts.length) return;
        this.qvIndex = newIdx;
        this.qvData = this.filteredProducts[newIdx];
        this.qvSeasonDays = !!(this.qvData.available_days && this.qvData.available_days.length > 0);
        this.qvVoorraadStand = this.qvData.voorraad_totaal;
        this._initQvAvailMode();
        this._resetChangelog();
      },

      // qvCounter, qvHasPrev, qvHasNext getters zitten in state.js
      // (Object.assign ondersteunt geen getter-mixing)

      // ── QuickView toggles + changelog ─────────────────────

      qvToggleActive: function () {
        var self = this;
        var product = this.qvData;
        if (!product) return;
        fetch('/api/products/manage/' + product.id + '/toggle/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ field: 'is_active' })
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            product.is_active = data.is_active;
            showToast('success', data.is_active ? gettext('Product geactiveerd') : gettext('Product gedeactiveerd'));
          })
          .catch(function () {
            showToast('error', gettext('Actie mislukt'));
          });
      },

      // De UI toont "Zichtbaar in webshop" (aan = zichtbaar); het veld eronder is
      // hide_from_webshop (aan = verborgen), dus de toggle werkt geinverteerd.
      qvToggleWebshopVisible: function () {
        var self = this;
        var product = this.qvData;
        if (!product) return;
        fetch('/api/products/manage/' + product.id + '/toggle/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify({ field: 'hide_from_webshop' })
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            product.hide_from_webshop = data.hide_from_webshop;
            // Effectieve status voor de lijst-stip = eigen vlag OF categorie-vlag
            // (OR-regel); de categorie-kant lezen we uit de al geladen catItems.
            var catHidden = (product.category_ids || []).some(function (cid) {
              var cat = self.catItems.find(function (c) { return c.id === cid; });
              return !!(cat && cat.hide_products_from_webshop);
            });
            product.kassa_only = data.hide_from_webshop || catHidden;
            showToast('success', data.hide_from_webshop ? gettext('Alleen aan de kassa') : gettext('Zichtbaar in de webshop'));
          })
          .catch(function () {
            showToast('error', gettext('Actie mislukt'));
          });
      },

      qvTogglePriceAvailable: function (priceId) {
        var self = this;
        var product = this.qvData;
        if (!product) return;
        fetch('/api/product-prices/' + priceId + '/toggle-available/', {
          method: 'PATCH',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            var prices = product.prices || [];
            for (var i = 0; i < prices.length; i++) {
              if (prices[i].id === priceId) {
                prices[i].is_available = data.is_available;
                break;
              }
            }
            showToast('success', data.is_available ? gettext('Prijs actief') : gettext('Prijs verborgen'));
          })
          .catch(function () {
            showToast('error', gettext('Actie mislukt'));
          });
      },

      qvToggleChangelog: function () {
        this.qvChangelogOpen = !this.qvChangelogOpen;
        if (this.qvChangelogOpen && !this.qvChangelogLoaded) {
          this.qvLoadChangelog();
        }
      },

      qvLoadChangelog: function () {
        var self = this;
        if (!this.qvData) return;
        fetch('/api/products/manage/' + this.qvData.id + '/changelog/', {
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            self.qvChangelog = data.slice(0, 5);
            self.qvChangelogLoaded = true;
          })
          .catch(function () {
            showToast('error', gettext('Geschiedenis laden mislukt'));
          });
      },

      _resetChangelog: function () {
        this.qvChangelog = [];
        this.qvChangelogOpen = false;
        this.qvChangelogLoaded = false;
      },

      // ── QuickView availability editing ─────────────────

      _initQvAvailMode: function () {
        var p = this.qvData;
        if (!p) { this.qvAvailMode = 'always'; return; }
        if (p.available_from || p.available_until) { this.qvAvailMode = 'season'; return; }
        if (p.available_days && p.available_days.length > 0) { this.qvAvailMode = 'days'; return; }
        this.qvAvailMode = 'always';
      },

      qvSetAvailMode: function (mode) {
        if (mode === this.qvAvailMode) return;
        this.qvAvailMode = mode;
        var p = this.qvData;
        if (!p) return;

        var data = {};
        var hasChanges = false;

        if (mode === 'always') {
          if (p.available_from) { data.available_from = null; hasChanges = true; }
          if (p.available_until) { data.available_until = null; hasChanges = true; }
          if (p.available_days && p.available_days.length > 0) { data.available_days = []; hasChanges = true; }
          p.available_from = null;
          p.available_until = null;
          p.available_days = [];
        } else if (mode === 'days') {
          if (p.available_from) { data.available_from = null; hasChanges = true; }
          if (p.available_until) { data.available_until = null; hasChanges = true; }
          p.available_from = null;
          p.available_until = null;
          if (!p.available_days) p.available_days = [];
        } else if (mode === 'season') {
          if (!p.available_days) p.available_days = [];
        }

        if (hasChanges) {
          this._qvPatchAvailability(data);
        }
      },

      qvToggleDay: function (dayNum) {
        var p = this.qvData;
        if (!p) return;
        if (!p.available_days) p.available_days = [];
        var idx = p.available_days.indexOf(dayNum);
        if (idx === -1) {
          p.available_days.push(dayNum);
          p.available_days.sort();
        } else {
          p.available_days.splice(idx, 1);
        }
        this._qvPatchAvailability({ available_days: p.available_days.slice() });
      },

      qvSetAvailField: function (field, value) {
        var p = this.qvData;
        if (!p) return;
        var val = value || null;
        if (p[field] === val) return;
        p[field] = val;
        var data = {};
        data[field] = val;
        this._qvPatchAvailability(data);
      },

      _qvPatchAvailability: function (data) {
        var product = this.qvData;
        if (!product) return;
        fetch('/api/products/manage/' + product.id + '/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify(data)
        })
          .then(function (resp) {
            if (resp.ok) {
              showToast('success', gettext('Beschikbaarheid opgeslagen'));
            } else {
              showToast('error', gettext('Opslaan mislukt'));
            }
          })
          .catch(function () { showToast('error', gettext('Opslaan mislukt')); });
      },

      // ── QuickView voorraad ───────────────────────────────
      // Zelfde buitendeur als het productformulier (PATCH op de product-API), zodat
      // opt-in en ijkpunt door dezelfde service lopen. De stand komt uit de respons
      // terug; nooit client-side uitrekenen, want de claims van andere kanalen kent
      // alleen de server.

      qvToggleVoorraad: function () {
        var product = this.qvData;
        if (!product) return;
        var aan = !product.houd_voorraad;
        var data = { houd_voorraad: aan };
        if (aan) {
          data.voorraad_stand = this.qvVoorraadStand != null ? this.qvVoorraadStand : 0;
        }
        this._qvPatchVoorraad(data, aan ? gettext('Voorraad bijhouden aan') : gettext('Voorraad bijhouden uit'));
      },

      qvSaveVoorraadStand: function () {
        var product = this.qvData;
        if (!product || !product.houd_voorraad) return;
        var stand = this.qvVoorraadStand != null ? this.qvVoorraadStand : 0;
        if (stand === product.voorraad_totaal) return;
        this._qvPatchVoorraad({ voorraad_stand: stand }, gettext('Voorraad opgeslagen'));
      },

      _qvPatchVoorraad: function (data, melding) {
        var self = this;
        var product = this.qvData;
        fetch('/api/products/manage/' + product.id + '/', {
          method: 'PATCH',
          headers: {
            'X-CSRFToken': this._csrfToken(),
            'Content-Type': 'application/json'
          },
          credentials: 'same-origin',
          body: JSON.stringify(data)
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('patch');
            return resp.json();
          })
          .then(function (body) {
            product.houd_voorraad = body.houd_voorraad;
            product.voorraad_totaal = body.voorraad_totaal;
            product.voorraad_beschikbaar = body.voorraad_beschikbaar;
            self.qvVoorraadStand = body.voorraad_totaal;
            showToast('success', melding);
          })
          .catch(function () { showToast('error', gettext('Opslaan mislukt')); });
      },

      // De telvorm "2 van 5 nog beschikbaar". Het totaal staat er bewust bij: bij
      // doorverkoop aan de balie moet "-2 van 5" leesbaar blijven.
      qvVoorraadSuffix: function (product) {
        if (!product || product.voorraad_beschikbaar == null) return '';
        if (product.voorraad_beschikbaar < 0) {
          return zin(gettext('van %(totaal)s, meer verkocht dan er lag'), { totaal: product.voorraad_totaal });
        }
        return zin(gettext('van %(totaal)s nog beschikbaar'), { totaal: product.voorraad_totaal });
      },

      // Een hoofdproduct met varianten houdt zelf geen voorraad: elke variant
      // telt apart (sinds 28 sep 2026), in de variant-editor van het formulier.
      qvHeeftVarianten: function (product) {
        return !!(product && (product.parent || (product.variants && product.variants.length > 0)));
      },

      qvVoorraadClass: function (product) {
        if (!product || product.voorraad_beschikbaar == null) return '';
        if (product.voorraad_beschikbaar <= 0) return 'is-out';
        if (product.voorraad_beschikbaar <= (product.low_stock_threshold || 3)) return 'is-low';
        return '';
      },

      _qvDayLabel: function (dayNum) {
        return dayNum >= 1 && dayNum <= 7 ? weekdagKort(dayNum % 7) : '';
      },
};

export { QuickviewMixin };
