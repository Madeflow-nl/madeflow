// @ts-nocheck
/* variants mixin (PLAN_FRONTEND_GODFILES COMMIT_17; editor uitgebreid COMMIT_5)
 *
 * Orchestrator voor de variant-kaart: toevoegen, verwijderen, bewerken
 * (gewicht + prijs-per-categorie via VariantPricesMixin) en herordenen (#8).
 * Prijsrij-logica zelf staat in variant-prices.js. Safari 14+ compatible.
 */

import { gettext, pgettext, zin } from './taal.js';

var VariantsMixin = {
      openVariantAdd: function () {
        this._collapseBlocks();
        this.showVariantAdd = true;
        this.newVariant = { variant_name: '', sku: '' };
      },

      cancelVariantAdd: function () {
        this.showVariantAdd = false;
      },

      saveVariant: function () {
        if (!this.newVariant.variant_name.trim()) {
          showToast('error', gettext('Variant naam is verplicht'));
          return;
        }
        var self = this;
        var payload = {
          name: this.product.name,
          variant_name: this.newVariant.variant_name,
          sku: this.newVariant.sku || '',
          parent: this.product.id || this.productId,
          vat_category: this.product.vat_category || null,
          display_order: this.variants.length,
          is_active: true
        };

        fetch('/api/products/manage/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify(payload)
        })
          .then(function (resp) {
            if (!resp.ok) {
              // De server legt uit waarom (bv. "Zet de voorraad eerst uit").
              return resp.json().then(function (body) {
                var reden = body && body.parent ? String(body.parent[0] || body.parent) : '';
                throw new Error(reden || 'Failed');
              });
            }
            return resp.json();
          })
          .then(function (data) {
            self.variants.push({
              id: data.id,
              variant_name: data.variant_name,
              sku: data.sku,
              weight_grams: data.weight_grams,
              weight_display: data.weight_display,
              display_order: data.display_order != null ? data.display_order : self.variants.length,
              default_price: null,
              default_price_incl: null,
              display_incl_vat: true
            });
            self.showVariantAdd = false;
            showToast('success', gettext('Variant toegevoegd'));
          })
          .catch(function (err) {
            var reden = err && err.message && err.message !== 'Failed' ? err.message : '';
            showToast('error', reden || gettext('Variant toevoegen mislukt'));
          });
      },

      confirmDeleteVariant: function (variant) {
        var self = this;
        showConfirm({
          title: gettext('Variant verwijderen'),
          desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt verwijderen?'), { naam: variant.variant_name }),
          confirmText: pgettext('definitief verwijderen', 'Verwijderen'),
          danger: true,
          onConfirm: function () {
            fetch('/api/products/manage/' + variant.id + '/', {
              method: 'DELETE',
              headers: { 'X-CSRFToken': self._csrfToken() },
              credentials: 'same-origin'
            })
              .then(function (resp) {
                if (resp.ok || resp.status === 204) {
                  self.variants = self.variants.filter(function (v) {
                    return v.id !== variant.id;
                  });
                  if (self.editingVariantId === variant.id) self.editingVariantId = null;
                  showToast('success', gettext('Variant verwijderd'));
                }
              })
              .catch(function () {
                showToast('error', gettext('Verwijderen mislukt'));
              });
          }
        });
      },

      // ── Bewerken (COMMIT_5) ─────────────────────────────────

      editVariant: function (variant) {
        this._collapseBlocks();
        var self = this;
        fetch('/api/products/manage/' + variant.id + '/', { credentials: 'same-origin' })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Not found');
            return resp.json();
          })
          .then(function (data) {
            self.editingVariantId = variant.id;
            self.editingVariant = {
              variant_name: data.variant_name || '',
              sku: data.sku || '',
              weight_grams: data.weight_grams != null ? data.weight_grams : null,
              stuks_per_batch: data.stuks_per_batch != null ? data.stuks_per_batch : null,
              recept_per_batch: data.recept_per_batch || null,
              volgt_recept: !!data.volgt_recept,
              display_order: data.display_order != null ? data.display_order : 0,
              is_active: data.is_active !== false,
              // Voorraad per variant: elke variant is zijn eigen pot.
              houd_voorraad: !!data.houd_voorraad,
              voorraad_stand: data.voorraad_totaal,
              voorraad_totaal: data.voorraad_totaal,
              voorraad_beschikbaar: data.voorraad_beschikbaar
            };
            self.editingVariantBtwRate = self._vatRate(data.vat_category);
            self.variantPriceRows = self._buildVariantPriceRows(data.prices);
          })
          .catch(function () {
            showToast('error', gettext('Variant laden mislukt'));
          });
      },

      toggleVariantVoorraad: function () {
        var v = this.editingVariant;
        v.houd_voorraad = !v.houd_voorraad;
        if (v.houd_voorraad && v.voorraad_stand == null) v.voorraad_stand = 0;
      },

      // Zelfde telvorm als het voorraadblok: "2 van 5 nog beschikbaar". Een
      // methode, geen getter: Object.assign in index.js zou een getter bij het
      // samenvoegen al evalueren, zonder component-state.
      variantVoorraadTekst: function () {
        var v = this.editingVariant;
        if (v.voorraad_beschikbaar == null) return '';
        if (v.voorraad_beschikbaar < 0) {
          return zin(gettext('%(beschikbaar)s van %(totaal)s, meer verkocht dan er lag'), { beschikbaar: v.voorraad_beschikbaar, totaal: v.voorraad_totaal });
        }
        return zin(gettext('%(beschikbaar)s van %(totaal)s nog beschikbaar'), { beschikbaar: v.voorraad_beschikbaar, totaal: v.voorraad_totaal });
      },

      cancelVariantEdit: function () {
        this.editingVariantId = null;
        this.variantPriceRows = [];
      },

      saveVariantEdit: function () {
        var self = this;
        var id = this.editingVariantId;
        if (!id) return;
        this.savingVariant = true;
        var token = this._csrfToken();
        var base = '/api/products/manage/' + id + '/';

        var metaPayload = {
          weight_grams: this.editingVariant.weight_grams || null,
          stuks_per_batch: parseInt(this.editingVariant.stuks_per_batch, 10) || null,
          display_order: this.editingVariant.display_order || 0,
          is_active: this.editingVariant.is_active
        };
        // Alleen-lezen velden van een variant die de receptversie volgt gaan niet mee (zie save.js).
        if (this.editingVariant.volgt_recept) {
          delete metaPayload.weight_grams;
          delete metaPayload.stuks_per_batch;
        }
        // Voorraad alleen meesturen als het blok zichtbaar was (bakkerij-vlag
        // aan), anders zou een verborgen 0 de stand wissen. Zelfde regel als save.js.
        if (this.voorraadActief) {
          metaPayload.houd_voorraad = this.editingVariant.houd_voorraad;
          if (this.editingVariant.houd_voorraad) {
            metaPayload.voorraad_stand = this.editingVariant.voorraad_stand != null
              ? this.editingVariant.voorraad_stand : 0;
          }
        }

        fetch(base, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
          credentials: 'same-origin',
          body: JSON.stringify(metaPayload)
        })
          .then(function (resp) {
            if (!resp.ok) {
              // De server legt uit waarom (bv. "Vul in hoeveel er nu op voorraad ligt").
              return resp.json().then(function (body) {
                var velden = body || {};
                var eerste = velden.voorraad_stand || velden.houd_voorraad || null;
                throw new Error(eerste ? String(eerste[0] || eerste) : 'meta');
              });
            }
            var entries = self._buildVariantPricePayload();
            if (!entries.length) return null;
            return fetch(base, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
              credentials: 'same-origin',
              body: JSON.stringify({ prices: entries })
            });
          })
          .then(function (resp) {
            if (resp && !resp.ok) throw new Error('prices');
            return self._refreshVariantRow(id);
          })
          .then(function () {
            self.editingVariantId = null;
            self.variantPriceRows = [];
            showToast('success', gettext('Variant opgeslagen'));
          })
          .catch(function (err) {
            var reden = err && err.message && err.message !== 'meta' && err.message !== 'prices'
              ? err.message : '';
            showToast('error', reden || gettext('Variant opslaan mislukt'));
          })
          .finally(function () {
            self.savingVariant = false;
          });
      },

      // ── Herordenen #8 (spiegelt moveOption) ─────────────────

      moveVariant: function (idx, dir) {
        var newIdx = idx + dir;
        if (newIdx < 0 || newIdx >= this.variants.length) return;
        var temp = this.variants[idx];
        this.variants.splice(idx, 1);
        this.variants.splice(newIdx, 0, temp);

        var self = this;
        var token = this._csrfToken();
        this.variants.forEach(function (v, i) {
          if (v.id) {
            v.display_order = i;
            fetch('/api/products/manage/' + v.id + '/', {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json', 'X-CSRFToken': token },
              credentials: 'same-origin',
              body: JSON.stringify({ display_order: i })
            });
          }
        });
      },

      // ── Helpers ─────────────────────────────────────────────

      _vatRate: function (vatId) {
        if (!vatId) return 0;
        for (var i = 0; i < this.vatCategories.length; i++) {
          if (this.vatCategories[i].id === vatId) return this.vatCategories[i].rate;
        }
        return 0;
      },

      _refreshVariantRow: function (id) {
        var self = this;
        return fetch('/api/products/manage/' + id + '/', { credentials: 'same-origin' })
          .then(function (resp) {
            if (!resp.ok) throw new Error('refresh');
            return resp.json();
          })
          .then(function (data) {
            var listRow = null;
            for (var i = 0; i < self.variants.length; i++) {
              if (self.variants[i].id === id) { listRow = self.variants[i]; break; }
            }
            if (!listRow) return;
            listRow.weight_grams = data.weight_grams;
            listRow.weight_display = data.weight_display;
            listRow.display_order = data.display_order;
            var def = (data.prices || []).filter(function (p) { return p.is_default; })[0];
            listRow.default_price = def ? def.price_excl : null;
            listRow.default_price_incl = def ? def.price_incl : null;
            listRow.display_incl_vat = def ? def.display_incl_vat : true;
          });
      },
};

export { VariantsMixin };
