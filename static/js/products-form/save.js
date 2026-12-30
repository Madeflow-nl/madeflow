// @ts-nocheck
/* save mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext, zin } from './taal.js';

var SaveMixin = {
      save: function () {
        var self = this;
        this.errors = {};

        // Client-side validation
        if (!this.product.name.trim()) {
          this.errors.name = gettext('Naam is verplicht');
          this._scrollToError();
          return;
        }
        if (!this.product.vat_category) {
          this.errors.vat_category = gettext('Kies een btw-categorie; zonder tarief kan niemand dit bestellen');
          this._scrollToError();
          return;
        }

        this.saving = true;

        // Compute is_new_until from toggle (zelfde +30-logica als de hint)
        var isNewUntil = null;
        if (this.showAsNew) {
          isNewUntil = this._computeNewUntilIso();
        }

        var payload = {
          name: this.product.name,
          sku: this.product.sku || '',
          description: this.product.description,
          short_description: this.product.short_description,
          ingredients_text: this.product.ingredients_text,
          allergens: this.product.allergens,
          weight_grams: this.product.weight_grams || null,
          weight_display: this.product.weight_display,
          stuks_per_batch: parseInt(this.product.stuks_per_batch, 10) || null,
          brievenbus_per_pakje: this.product.brievenbus_per_pakje || null,
          retourneerbaar: this.product.retourneerbaar !== false,
          baking_reminder_enabled: this.product.baking_reminder_enabled !== false,
          tip: this.product.tip || '',
          herkomst: this.product.herkomst || '',
          supplier: this.product.supplier || null,
          productie_soort: this.product.productie_soort || null,
          gang: this.product.gang || 1,
          gebruik: this.product.gebruik || '',
          waarom_de_bakker: this.product.waarom_de_bakker || '',
          kenmerken: (this.product.kenmerken || []).filter(function (k) { return k.sleutel && k.waarde; }),
          vragen: (this.product.vragen || []).filter(function (v) { return v.vraag && v.antwoord; }),
          producten_in_recept: this.product.is_digitaal ? (this.product.producten_in_recept || []).map(Number) : [],
          biologisch: this.product.biologisch === true,
          bio_landbouw: this.product.bio_landbouw || '',
          meer_info_url: this.product.meer_info_url || '',
          tags: this.product.tags,
          is_active: this.product.is_active,
          is_featured: this.product.is_featured,
          is_new_until: isNewUntil,
          category_ids: this.product.category_ids,
          recipe: this.product.recipe || null,
          recipe_synced_at: this.product.recipe_synced_at || null,
          massabalans_ingredient: this.product.recipe ? null : (this.product.massabalans_ingredient || null),
          vat_category: this.product.vat_category || null,
          available_from: this.product.available_from || null,
          available_until: this.product.available_until || null,
          available_days: this.product.available_days || [],
          min_order_cutoff_days: this.product.min_order_cutoff_days || null,
          daily_capacity: this.hasDailyCapacity ? (this.product.daily_capacity || null) : null,
          low_stock_threshold: this.product.low_stock_threshold || 3,
          weekly_capacity: this.hasWeeklyCapacity ? (this.product.weekly_capacity || null) : null,
          hide_outside_availability: this.product.hide_outside_availability,
          hide_when_sold_out: this.product.hide_when_sold_out,
          hide_from_webshop: this.product.hide_from_webshop,
          houd_voorraad: this.product.houd_voorraad,
          // Alleen volledig ingevulde bereiken meesturen. Nul is een aantal
          // (0 = deze periode niks verkopen), dus op null/leeg checken, niet op falsy.
          period_limits: (this.product.period_limits || []).filter(function (pl) {
            return pl.start_date && pl.end_date && pl.capacity != null && pl.capacity !== '';
          }).map(function (pl) {
            var row = { start_date: pl.start_date, end_date: pl.end_date, capacity: pl.capacity };
            if (pl.id) row.id = pl.id;
            return row;
          }),
          exclude_from_production: this.product.exclude_from_production,
          is_boeking: this.product.is_boeking,
          is_digitaal: this.product.is_digitaal === true,
          allows_custom_text: this.product.allows_custom_text,
          custom_text_fee: this.product.allows_custom_text
            ? (this.product.custom_text_fee || null)
            : null,
          custom_text_max_chars: this.product.allows_custom_text
            ? (this.product.custom_text_max_chars || null)
            : null,
          energy_kj: this.product.energy_kj,
          fat: this.product.fat,
          saturated_fat: this.product.saturated_fat,
          carbohydrates: this.product.carbohydrates,
          sugars: this.product.sugars,
          protein: this.product.protein,
          salt: this.product.salt
        };

        // Het antwoord op "wat klopt?" als gewicht en batch niet bij elkaar passen.
        if (this.gewichtKeuzeAntwoord) payload.gewicht_keuze = this.gewichtKeuzeAntwoord;

        // Volgt het product de receptversie, dan staan gewicht en stuks per batch alleen-lezen
        // op het scherm. Ze gaan niet mee: een formulier dat openstond terwijl een versie in
        // gebruik ging, stuurde anders het oude gewicht en kon niet meer opslaan.
        if (this.product.volgt_recept) {
          delete payload.weight_grams;
          delete payload.stuks_per_batch;
        }

        // "Op voorraad" gaat alleen mee als het blok ook echt zichtbaar was: de
        // bakkerij moet voorraad bijhouden EN dit artikel ook. Staat de
        // bakkerij-vlag uit, dan heeft de client geen stand gekregen en zou hij
        // hier een 0 sturen die de voorraad wist. De server is verder idempotent:
        // klopt het getal al, dan boekt hij geen nieuw ijkpunt (dat zou het
        // telvenster opschuiven). Met varianten is het blok verborgen (voorraad
        // per variant): dan gaat er ook geen stand mee, anders weigert de server.
        if (this.voorraadActief && this.product.houd_voorraad && this.variants.length === 0) {
          payload.voorraad_stand = this.voorraadStand != null ? this.voorraadStand : 0;
        }

        // Verwijderen in het formulier wist alleen de preview; zonder deze null
        // bleef de foto op de server staan en kwam hij na herladen terug.
        if (this.imageRemoved && !this.imageBlob) payload.image = null;
        if (this.imageSecondaryRemoved && !this.imageSecondaryBlob) payload.image_secondary = null;

        var url = this.isNew
          ? '/api/products/manage/'
          : '/api/products/manage/' + this.product.id + '/';
        var method = this.isNew ? 'POST' : 'PATCH';

        fetch(url, {
          method: method,
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': this._csrfToken()
          },
          credentials: 'same-origin',
          body: JSON.stringify(payload)
        })
          .then(function (resp) {
            if (!resp.ok) {
              return resp.json().then(function (errs) {
                self.errors = errs;
                // Alleen de keuze tussen batch- en productgewicht: zeg dat, niet "controleer".
                var alleenKeuze = errs && errs.gewicht_keuze && Object.keys(errs).length === 1;
                showToast('error', alleenKeuze
                  ? gettext('Kies eerst wat klopt: het gewicht van het product of dat van de batch.')
                  : gettext('Controleer de invoer'));
                self._scrollToError();
                throw new Error('validation');
              });
            }
            return resp.json();
          })
          .then(function (data) {
            self.product.id = data.id;
            self._setVoorraad(data);
            self.imageRemoved = false;
            self.imageSecondaryRemoved = false;

            // Sequentieel: eerst image, dan prijzen (voorkom race condition)
            var imageStep = (self.imageBlob || self.imageSecondaryBlob)
              ? self._uploadImage(data.id)
              : Promise.resolve();

            return imageStep.then(function () {
              return self._uploadDownload(data.id);
            }).then(function () {
              return self._savePrices(data.id);
            }).then(function () {
              return data;
            });
          })
          .then(function (data) {
            self.gewichtKeuzeOpgeslagen();
            showToast('success', self.isNew ? gettext('Product aangemaakt') : gettext('Product opgeslagen'));
            if (self.isNew) {
              window.location.href = '/products/' + data.id + '/bewerken/';
            }
          })
          .catch(function (err) {
            if (err.message !== 'validation') {
              showToast('error', gettext('Opslaan mislukt'));
            }
          })
          .finally(function () {
            self.saving = false;
          });
      },

      _uploadImage: function (productId) {
        var formData = new FormData();
        if (this.imageBlob) {
          formData.append('image', this.imageBlob, 'product.jpg');
        }
        if (this.imageSecondaryBlob) {
          formData.append('image_secondary', this.imageSecondaryBlob, 'product_secondary.jpg');
        }

        return fetch('/api/products/manage/' + productId + '/', {
          method: 'PATCH',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin',
          body: formData
        });
      },

      // De pdf van een digitaal product: los na het product, zoals de foto. Een 400
      // (geen pdf, te groot) toont de fout bij het veld en stopt het opslaan.
      _uploadDownload: function (productId) {
        var self = this;
        if (!this.downloadFile) return Promise.resolve();
        var formData = new FormData();
        formData.append('download_bestand', this.downloadFile, 'download.pdf');
        return fetch('/api/products/manage/' + productId + '/', {
          method: 'PATCH',
          headers: { 'X-CSRFToken': this._csrfToken() },
          credentials: 'same-origin',
          body: formData
        }).then(function (resp) {
          if (!resp.ok) {
            return resp.json().then(function (errs) {
              self.errors = errs;
              showToast('error', gettext('Controleer de pdf'));
              self._scrollToError();
              throw new Error('validation');
            });
          }
          return resp.json().then(function (data) {
            self.downloadFile = null;
            self.product.download_bestand = data.download_bestand || '';
          });
        });
      },

      _savePrices: function (productId) {
        var self = this;
        var token = this._csrfToken();
        var promises = [];

        this.prices.forEach(function (price) {
          // Dual-payload-tolerantie (ADR-0006 Regel 3): voor B2C tikt bakker
          // incl-prijs, server doet de incl_to_excl conversie naar 6-decimal
          // storage. Voor B2B blijft het excl-pad (geen round-trip nodig).
          var fieldName, value;
          if (price.display_incl_vat) {
            fieldName = 'price_incl';
            value = price.price_incl;
          } else {
            fieldName = 'price';
            value = price.price_excl;
          }
          // Vangnet: normaliseer komma naar punt (bijv. bij plakken zonder auto-calc)
          if (value) value = String(value).replace(',', '.');
          if (!value || parseFloat(value) === 0) return;

          var pricePayload, priceUrl, priceMethod;
          if (price.id) {
            // Update existing price
            priceUrl = '/api/products/manage/' + productId + '/';
            priceMethod = 'PATCH';
            var updateEntry = { id: price.id, is_available: price.is_available };
            updateEntry[fieldName] = value;
            pricePayload = { prices: [updateEntry] };
          } else {
            // Create new price (flat payload)
            priceUrl = '/api/products/manage/' + productId + '/';
            priceMethod = 'PATCH';
            pricePayload = { category: price.category, is_available: price.is_available };
            pricePayload[fieldName] = value;
          }

          promises.push(
            fetch(priceUrl, {
              method: priceMethod,
              headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': token
              },
              credentials: 'same-origin',
              body: JSON.stringify(pricePayload)
            })
              .then(function (resp) {
                if (!resp.ok) {
                  return resp.json().then(function (err) {
                    console.error('Prijs opslaan mislukt:', price.category_name, err);
                    showToast('error', zin(gettext('Prijs "%(naam)s" niet opgeslagen'), { naam: price.category_name }));
                  });
                }
              })
          );
        });

        return promises.length > 0 ? Promise.all(promises) : Promise.resolve();
      },

      _scrollToError: function () {
        this.$nextTick(function () {
          // Scroll bij voorkeur naar de samenvatting bovenaan (toont alle
          // foutieve velden); val terug op de eerste inline-fout.
          var el = document.querySelector('.pf-error-summary')
            || document.querySelector('.form-error');
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        });
      },

      // Leesbare tekst voor een per-veld fout. DRF levert een array
      // (["..."]), client-side soms een string - beide -> tekst.
      errorText: function (field) {
        var v = this.errors ? this.errors[field] : null;
        if (v == null) return '';
        return Array.isArray(v) ? v.join(' ') : String(v);
      },

      // Klik in de samenvatting: scroll naar het veld (via data-error-field)
      // en focus het eerste invoerelement zodat de bakker direct kan corrigeren.
      scrollToField: function (field) {
        this.$nextTick(function () {
          var group = document.querySelector('[data-error-field="' + field + '"]');
          if (!group) return;
          group.scrollIntoView({ behavior: 'smooth', block: 'center' });
          var focusable = group.querySelector('input, select, textarea, button');
          if (focusable) focusable.focus();
        });
      },
};

export { SaveMixin };
