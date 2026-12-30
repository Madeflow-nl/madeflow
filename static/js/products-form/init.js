// @ts-nocheck
/* init mixin (PLAN_FRONTEND_GODFILES COMMIT_17) */

import { gettext } from './taal.js';

var InitMixin = {
      init: function () {
        var self = this;

        // Read config from DOM
        var configEl = document.getElementById('form-config');
        if (configEl) {
          var config = JSON.parse(configEl.textContent);
          this.isNew = config.is_new;
          this.productId = config.product_id || null;
          this.categories = config.categories || [];
          this.priceCategories = config.price_categories || [];
          this.vatCategories = config.vat_categories || [];
          this.defaultVatCategory = config.default_vat_category || 0;
          if (this.isNew) this.product.vat_category = this.defaultVatCategory;
          this.allergens = config.allergens || [];
          if (config.tenant_order_cutoff_days != null) {
            this.tenantOrderCutoffDays = config.tenant_order_cutoff_days;
          }
          this.tenantCutoffTime = config.tenant_cutoff_time || '';
          this.voorraadActief = config.tenant_voorraad_actief || false;
          var receptVooraf = config.recept_vooraf || null;
        }

        // Init price rows (one per price category)
        this.prices = this.priceCategories.map(function (pc) {
          return {
            category: pc.id,
            category_name: pc.name,
            category_slug: pc.slug,
            display_incl_vat: pc.display_incl_vat,
            source_category_id: pc.source_category_id || null,
            discount_percentage: pc.discount_percentage ? parseFloat(pc.discount_percentage) : null,
            price_incl: '',
            price_excl: '',
            is_available: true
          };
        });

        // Recept, gewicht of stuks veranderd: vraag meteen of batch en product bij elkaar passen.
        ['product.recipe', 'product.weight_grams', 'product.stuks_per_batch'].forEach(function (pad) {
          self.$watch(pad, function () { self.gewichtKeuzeVeranderd(); });
        });

        if (!this.isNew && this.productId) {
          this._loadProduct();
        } else {
          this.loaded = true;
          if (receptVooraf) this.kiesReceptVooraf(receptVooraf);
        }
      },

      // ── Load existing product ──────────────────────────────

      _loadProduct: function () {
        var self = this;
        fetch('/api/products/manage/' + this.productId + '/', {
          credentials: 'same-origin'
        })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Not found');
            return resp.json();
          })
          .then(function (data) {
            self.product.id = data.id;
            self.product.name = data.name || '';
            self.product.sku = data.sku || '';
            self.product.description = data.description || '';
            self.product.short_description = data.short_description || '';
            self.product.is_active = data.is_active;
            self.product.is_featured = data.is_featured || false;
            self.product.ingredients_text = data.ingredients_text || '';
            self.product.allergens = data.allergens || [];
            self.product.weight_grams = data.weight_grams;
            self.product.weight_display = data.weight_display || '';
            self.product.stuks_per_batch = data.stuks_per_batch;
            self.product.recept_per_batch = data.recept_per_batch || null;
            // Receptversies: gewicht en stuks per batch volgen het recept (alleen-lezen, 6 dec 2026).
            self.product.volgt_recept = !!data.volgt_recept;
            self.volgtReceptGeladen = self.product.volgt_recept;
            self.product.brievenbus_per_pakje = data.brievenbus_per_pakje;
            self.product.retourneerbaar = data.retourneerbaar !== false;
            self.product.baking_reminder_enabled = data.baking_reminder_enabled !== false;
            self.product.tip = data.tip || '';
            self.product.herkomst = data.herkomst || '';
            self.product.supplier = data.supplier || '';
            self.product.productie_soort = data.productie_soort || '';
            self.product.gang = data.gang || 1;
            self.product.gebruik = data.gebruik || '';
            self.product.waarom_de_bakker = data.waarom_de_bakker || '';
            self.product.kenmerken = data.kenmerken || [];
            self.product.vragen = data.vragen || [];
            self.product.producten_in_recept = (data.producten_in_recept || []).map(String);
            self.product.biologisch = data.biologisch === true;
            self.product.bio_landbouw = data.bio_landbouw || '';
            self.product.meer_info_url = data.meer_info_url || '';
            self.product.tags = data.tags || [];
            self.product.category_ids = data.category_ids || [];
            self.product.recipe = data.recipe;
            self.product.recipe_name = data.recipe_name;
            self.product.recipe_synced_at = data.recipe_synced_at || null;
            // Eigen ingrediëntentekst die een nieuw allergeen mogelijk niet noemt (productowner 10 dec, 1a).
            self.product.declaratie_mist = data.declaratie_mist || [];
            self.product.massabalans_ingredient = data.massabalans_ingredient || null;
            self.product.massabalans_ingredient_naam = data.massabalans_ingredient_naam || null;
            self.isRecipeStale = data.is_recipe_stale || false;
            // Een oud product zonder tarief krijgt het voorstel-tarief te zien in
            // plaats van een lege keuze: opslaan zonder btw-categorie kan niet meer.
            self.product.vat_category = data.vat_category || self.defaultVatCategory || 0;
            self.product.parent = data.parent;
            self.product.variant_name = data.variant_name || '';

            // Beschikbaarheid
            self.product.available_from = data.available_from || '';
            self.product.available_until = data.available_until || '';
            self.product.available_days = data.available_days || [];
            self.product.min_order_cutoff_days = data.min_order_cutoff_days != null ? data.min_order_cutoff_days : null;
            self.product.daily_capacity = data.daily_capacity != null ? data.daily_capacity : null;
            self.product.low_stock_threshold = data.low_stock_threshold != null ? data.low_stock_threshold : 3;
            self.hasDailyCapacity = data.daily_capacity != null;
            self.product.weekly_capacity = data.weekly_capacity != null ? data.weekly_capacity : null;
            self.hasWeeklyCapacity = data.weekly_capacity != null;
            self.product.hide_outside_availability = data.hide_outside_availability || false;
            self.product.hide_when_sold_out = data.hide_when_sold_out || false;
            // Ontbrak: het formulier begon op "zichtbaar" en stuurde bij elke opslag false mee,
            // zodat "alleen aan de kassa" bij opslaan/Sync nu terugsprong (Pain Sportif, 10 dec 2026).
            self.product.hide_from_webshop = data.hide_from_webshop || false;
            self.product.houd_voorraad = data.houd_voorraad || false;
            self._setVoorraad(data);
            self.product.period_limits = (data.period_limits || []).map(function (pl) {
              return {
                id: pl.id,
                start_date: pl.start_date || '',
                end_date: pl.end_date || '',
                capacity: pl.capacity != null ? pl.capacity : null
              };
            });
            self.product.exclude_from_production = data.exclude_from_production || false;
            self.product.is_boeking = data.is_boeking || false;
            self.product.is_digitaal = data.is_digitaal === true;
            self.product.download_bestand = data.download_bestand || '';
            self.product.allows_custom_text = data.allows_custom_text || false;
            self.product.custom_text_fee = data.custom_text_fee != null ? data.custom_text_fee : null;
            self.product.custom_text_max_chars = data.custom_text_max_chars != null ? data.custom_text_max_chars : null;
            self.product.energy_kj = data.energy_kj != null ? data.energy_kj : null;
            self.product.fat = data.fat != null ? data.fat : null;
            self.product.saturated_fat = data.saturated_fat != null ? data.saturated_fat : null;
            self.product.carbohydrates = data.carbohydrates != null ? data.carbohydrates : null;
            self.product.sugars = data.sugars != null ? data.sugars : null;
            self.product.protein = data.protein != null ? data.protein : null;
            self.product.salt = data.salt != null ? data.salt : null;
            self._initAvailabilityMode();

            // Nieuw-vlag
            if (data.is_new_until) {
              var today = new Date().toISOString().slice(0, 10);
              self.showAsNew = data.is_new_until >= today;
              // Opgeslagen datum alleen bewaren als die nog loopt; anders valt de
              // hint terug op vandaag+30 (wat opslaan zou zetten).
              self.savedIsNewUntil = self.showAsNew ? data.is_new_until : null;
            } else {
              self.showAsNew = false;
              self.savedIsNewUntil = null;
            }

            // Image preview
            if (data.image) {
              self.imagePreview = data.image;
            }
            if (data.image_secondary) {
              self.imageSecondaryPreview = data.image_secondary;
            }

            // Map prices from API to form
            if (data.prices) {
              data.prices.forEach(function (apiPrice) {
                for (var i = 0; i < self.prices.length; i++) {
                  if (self.prices[i].category === apiPrice.category) {
                    self.prices[i].id = apiPrice.id;
                    self.prices[i].price_incl = String(apiPrice.price_incl || '').replace('.', ',');
                    self.prices[i].price_excl = String(apiPrice.price_excl || '').replace('.', ',');
                    self.prices[i].is_available = apiPrice.is_available;
                    break;
                  }
                }
              });
            }

            // Variants — toon op display_order (herorden-volgorde), dan naam.
            self.variants = (data.variants || []).slice().sort(function (a, b) {
              var d = (a.display_order || 0) - (b.display_order || 0);
              return d !== 0 ? d : (a.variant_name || '').localeCompare(b.variant_name || '');
            });

            // Options (dual excl/incl fields)
            self.options = (data.options || []).map(function (opt) {
              var excl = parseFloat(opt.price_adjustment) || 0;
              var rate = self.btwRate;
              var incl = Math.round(excl * (1 + rate) * 100) / 100;
              return {
                id: opt.id,
                name: opt.name,
                price_adjustment: self._formatDecimal(opt.price_adjustment),
                price_adjustment_incl: incl.toFixed(2).replace('.', ','),
                is_active: opt.is_active,
                display_order: opt.display_order
              };
            });

            self.loaded = true;
            self.checkAllergenHints();
          })
          .catch(function () {
            showToast('error', gettext('Product laden mislukt'));
          });
      },
};

export { InitMixin };
