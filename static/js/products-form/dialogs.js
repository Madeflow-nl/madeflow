// @ts-nocheck
/* dialogs mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext, zin } from './taal.js';

var DialogsMixin = {
      openDuplicateDialog: function () {
        this.duplicateName = zin(gettext('%(naam)s (kopie)'), { naam: this.product.name });
        this.duplicateCopyPrices = true;
        this.duplicateCopyCategories = true;
        this.duplicateCopyRecipe = false;
        this.duplicateZichtbaar = false;
        this.showDuplicateDialog = true;
      },

      closeDuplicateDialog: function () {
        this.showDuplicateDialog = false;
      },

      confirmDuplicate: function () {
        var self = this;
        var id = this.productId || this.product.id;
        fetch('/api/products/manage/' + id + '/duplicate/', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify({
            name: this.duplicateName,
            copy_prices: this.duplicateCopyPrices,
            copy_categories: this.duplicateCopyCategories,
            copy_recipe: this.duplicateCopyRecipe,
            zichtbaar: this.duplicateZichtbaar
          })
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Failed');
            return resp.json();
          })
          .then(function (data) {
            showToast('success', zin(gettext('“%(naam)s” aangemaakt'), { naam: data.name }));
            window.location.href = '/products/' + data.id + '/bewerken/';
          })
          .catch(function () {
            showToast('error', gettext('Dupliceren mislukt'));
          });
      },

      // ── Sync dialog ──────────────────────────────────────

      /**
       * Variant op een basisdeeg: het stuksgewicht van de variant (basisdeeg + extra's) als
       * voorstel voor het productgewicht (besluit productowner 7 dec 2026). Alleen aangevinkt als het
       * product nog geen gewicht heeft: een getypt productgewicht blijft staan tot de bakker kiest.
       */
      gewichtVoorstelTonen: function () {
        return !!this.syncData.voorstel_gewicht && !this.product.volgt_recept;
      },
      gewichtVoorstelAan: function () {
        return this.gewichtVoorstelTonen() && !this.product.weight_grams;
      },

      confirmSync: function () {
        if (this.syncGewicht && this.gewichtVoorstelTonen()) {
          this.product.weight_grams = this.syncData.voorstel_gewicht;
        }
        if (this.syncIngredients && this.syncData.ingredients_text) {
          this.product.ingredients_text = this.syncData.ingredients_text;
        }
        if (this.syncAllergens && this.syncData.allergens.length > 0) {
          this.product.allergens = this.syncData.allergens.slice();
        }
        // Fail-closed vangnet: ook als de checkbox op een andere weg aan komt te staan,
        // gaat een onvolledige tabel nooit naar het product.
        if (
          this.syncNutrition &&
          this.syncData.nutrition_per_100g &&
          this.syncData.nutrition_per_100g.is_complete === true
        ) {
          var n = this.syncData.nutrition_per_100g;
          this.product.energy_kj = n.energy_kj;
          this.product.fat = n.fat;
          this.product.saturated_fat = n.saturated_fat;
          this.product.carbohydrates = n.carbohydrates;
          this.product.sugars = n.sugars;
          this.product.protein = n.protein;
          this.product.salt = n.salt;
        }
        this.product.recipe_synced_at = new Date().toISOString();
        this.isRecipeStale = false;
        this.checkAllergenHints();
        this.showSyncDialog = false;

        // Mark related recipe alerts as read
        if (this.syncRecipeId) {
          var token = document.querySelector('[name=csrfmiddlewaretoken]');
          var csrfValue = token ? token.value : '';
          fetch('/api/alerts/mark-related-read/', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfValue },
            body: JSON.stringify({ related_object_type: 'recipe', related_object_id: this.syncRecipeId })
          });
        }
      },

      cancelSync: function () {
        this.showSyncDialog = false;
      },

      openResyncDialog: function () {
        var self = this;
        if (!this.product.recipe) return;
        fetch('/recipes/api/recipes/?id=' + encodeURIComponent(this.product.recipe), {
          credentials: 'same-origin'
        })
          .then(function (resp) { return resp.json(); })
          .then(function (data) {
            var match = null;
            for (var i = 0; i < data.length; i++) {
              if (data[i].id === self.product.recipe) {
                match = data[i];
                break;
              }
            }
            if (!match) {
              showToast('error', gettext('Recept niet gevonden'));
              return;
            }
            self.syncRecipeId = match.id;
            self.syncData = {
              recipe_name: match.name,
              ingredients_text: match.ingredients_text || '',
              allergens: match.allergens || [],
              allergen_labels: match.allergen_labels || [],
              nutrition_per_100g: null,
              voorstel_gewicht: match.voorstel_gewicht || null,
              voorstel_afwegen: match.voorstel_afwegen || null
            };
            self.syncGewicht = self.gewichtVoorstelAan();
            self.syncIngredients = true;
            self.syncAllergens = true;
            self.syncNutrition = true;

            // Fetch nutrition from calculate endpoint
            fetch('/recipes/api/calculate/' + match.id + '/', { credentials: 'same-origin' })
              .then(function (resp) { return resp.ok ? resp.json() : null; })
              .then(function (calcData) {
                if (calcData && calcData.nutrition_per_100g) {
                  // Altijd tonen (de dialoog legt uit waarom het niet mag), maar alleen
                  // aanvinken als de tabel compleet is: een recept met een ingredient zonder
                  // waarden rekent dat ingredient als 0 en levert dus een te laag etiket.
                  self.syncData.nutrition_per_100g = calcData.nutrition_per_100g;
                  self.syncNutrition = calcData.nutrition_per_100g.is_complete === true;
                }
              })
              .catch(function () { /* nutrition optional */ });

            self.showSyncDialog = true;
          })
          .catch(function () {
            showToast('error', gettext('Receptgegevens ophalen mislukt'));
          });
      },

      // ── Archive ────────────────────────────────────────────

      confirmArchive: function () {
        var self = this;
        var id = this.productId || this.product.id;
        showConfirm({
          title: gettext('Archiveren'),
          desc: zin(gettext('Weet je zeker dat je “%(naam)s” wilt archiveren?'), { naam: this.product.name }),
          confirmText: gettext('Archiveren'),
          danger: true,
          onConfirm: function () {
            fetch('/api/products/manage/' + id + '/archive/', {
              method: 'POST',
              headers: { 'X-CSRFToken': self._csrfToken() },
              credentials: 'same-origin'
            })
              .then(function (resp) {
                if (resp.ok) {
                  showToast('success', gettext('Product gearchiveerd'));
                  window.location.href = '/products/';
                }
              })
              .catch(function () {
                showToast('error', gettext('Archiveren mislukt'));
              });
          }
        });
      },
};

export { DialogsMixin };
