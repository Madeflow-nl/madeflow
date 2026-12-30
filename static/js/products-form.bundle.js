"use strict";
(() => {
  // static/js/products-form/taal.js
  var gettext = window.django && typeof django.gettext === "function" ? django.gettext : function(s) {
    return s;
  };
  var ngettext = window.django && typeof django.ngettext === "function" ? django.ngettext : function(een, meer, n) {
    return n === 1 ? een : meer;
  };
  var pgettext = window.django && typeof django.pgettext === "function" ? django.pgettext : function(c, s) {
    return s;
  };
  var zin = (fmt, waarden) => fmt.replace(/%\((\w+)\)s/g, (_, k) => waarden[k]);
  var taal = (document.documentElement.getAttribute("lang") || "nl").toLowerCase().slice(0, 2);
  var locale = { en: "en-GB", de: "de-DE", fr: "fr-FR" }[taal] || "nl-NL";
  function weekdagKort(dagNummer) {
    return new Date(2026, 10, 15 + dagNummer).toLocaleDateString(locale, { weekday: "short" });
  }
  function weekdagLang(dagNummer) {
    return new Date(2026, 10, 15 + dagNummer).toLocaleDateString(locale, { weekday: "long" });
  }
  function datumLang(datum) {
    return datum.toLocaleDateString(locale, { day: "numeric", month: "long", year: "numeric" });
  }

  // static/js/products-form/state.js
  var PRODUCT_FIELD_LABELS = {
    name: gettext("Naam"),
    sku: gettext("SKU"),
    short_description: gettext("Korte beschrijving"),
    description: gettext("Beschrijving"),
    meer_info_url: gettext("Link naar meer info"),
    allergens: gettext("Allergenen"),
    weight_grams: gettext("Gewicht"),
    vat_category: gettext("BTW-categorie"),
    low_stock_threshold: gettext("Drempel 'bijna op'"),
    min_order_cutoff_days: gettext("Besteltijd-ondergrens"),
    custom_text_fee: gettext("Meerprijs tekst"),
    custom_text_max_chars: gettext("Max. tekens tekst"),
    daily_capacity: gettext("Max. per dag")
  };
  function initialProductFormState() {
    return {
      // ── Configuration (from DOM) ──────────────────────────
      isNew: true,
      productId: null,
      categories: [],
      priceCategories: [],
      vatCategories: [],
      defaultVatCategory: 0,
      allergens: [],
      // ── Product state ──────────────────────────────────────
      product: {
        name: "",
        sku: "",
        description: "",
        short_description: "",
        is_active: true,
        is_featured: false,
        ingredients_text: "",
        allergens: [],
        weight_grams: null,
        weight_display: "",
        stuks_per_batch: null,
        recept_per_batch: null,
        volgt_recept: false,
        brievenbus_per_pakje: null,
        retourneerbaar: true,
        baking_reminder_enabled: true,
        tip: "",
        herkomst: "",
        supplier: "",
        productie_soort: "",
        gang: 1,
        gebruik: "",
        waarom_de_bakker: "",
        kenmerken: [],
        vragen: [],
        producten_in_recept: [],
        biologisch: false,
        bio_landbouw: "",
        meer_info_url: "",
        tags: [],
        category_ids: [],
        recipe: null,
        recipe_name: null,
        recipe_synced_at: null,
        declaratie_mist: [],
        massabalans_ingredient: null,
        massabalans_ingredient_naam: null,
        vat_category: 0,
        parent: null,
        variant_name: "",
        available_from: "",
        available_until: "",
        available_days: [],
        min_order_cutoff_days: null,
        daily_capacity: null,
        low_stock_threshold: 3,
        weekly_capacity: null,
        hide_outside_availability: false,
        hide_when_sold_out: false,
        hide_from_webshop: false,
        houd_voorraad: false,
        period_limits: [],
        exclude_from_production: false,
        is_boeking: false,
        is_digitaal: false,
        download_bestand: "",
        allows_custom_text: false,
        custom_text_fee: null,
        custom_text_max_chars: null,
        energy_kj: null,
        fat: null,
        saturated_fat: null,
        carbohydrates: null,
        sugars: null,
        protein: null,
        salt: null
      },
      availabilityMode: "always",
      seasonDaysEnabled: false,
      hasDailyCapacity: false,
      hasWeeklyCapacity: false,
      isRecipeStale: false,
      // ── Voorraad ───────────────────────────────────────────
      // voorraadActief = de bakkerij-brede schakelaar (tab Recepturen). Staat
      // die uit, dan tonen we het blok niet: een schuifje dat niets doet is
      // erger dan geen schuifje.
      voorraadActief: false,
      // Wat er volgens de server op de plank ligt (ijkpunt + inleg). Dit is het
      // invoerveld "Op voorraad".
      voorraadStand: null,
      // Wat daarvan nog vrij is, server-berekend. Mag negatief zijn: de balie
      // verkoopt door. Nooit client-side uitrekenen.
      voorraadBeschikbaar: null,
      voorraadTotaal: null,
      // Algemene besteltijd (tenant), gevuld vanuit form-config in init.
      tenantOrderCutoffDays: 1,
      tenantCutoffTime: "",
      // ── Prices ─────────────────────────────────────────────
      prices: [],
      // ── Variants ───────────────────────────────────────────
      variants: [],
      showVariantAdd: false,
      newVariant: { variant_name: "", sku: "" },
      // Variant-editor (COMMIT_5): welke variant in bewerk-modus + zijn prijsrijen.
      editingVariantId: null,
      editingVariant: {
        variant_name: "",
        sku: "",
        weight_grams: null,
        display_order: 0,
        is_active: true,
        houd_voorraad: false,
        voorraad_stand: null,
        voorraad_totaal: null,
        voorraad_beschikbaar: null
      },
      editingVariantBtwRate: 0,
      variantPriceRows: [],
      savingVariant: false,
      // ── Options ────────────────────────────────────────────
      options: [],
      showOptionAdd: false,
      newOption: { name: "", price_adjustment: "0,00" },
      // Optieprijzen-per-categorie editor (COMMIT_6): welke optie open staat +
      // zijn per-categorie prijsrijen (matrix uit de category-prices API).
      editingOptionId: null,
      optionPriceRows: [],
      savingOptionPrices: false,
      // ── Pdf van een digitaal product ──────────────────────
      downloadFile: null,
      // ── Image ──────────────────────────────────────────────
      imagePreview: null,
      imageBlob: null,
      // Verwijderd in het formulier: bij opslaan ook op de server wissen.
      imageRemoved: false,
      // ── Secondary image ──────────────────────────────────
      imageSecondaryPreview: null,
      imageSecondaryBlob: null,
      imageSecondaryRemoved: false,
      // ── Recipe search ──────────────────────────────────────
      recipeQuery: "",
      recipeResults: [],
      recipeSearching: false,
      _recipeTimeout: null,
      // ── Grondstof voor de massabalans (PLAN_MASSABALANS_DOORVERKOOP) ──
      grondstofQuery: "",
      grondstofResults: [],
      _grondstofTimeout: null,
      // ── Tags ───────────────────────────────────────────────
      tagInput: "",
      // ── Allergen hints ─────────────────────────────────────
      allergenHints: [],
      // ── Changelog ──────────────────────────────────────────
      changelog: [],
      changelogOpen: false,
      changelogLoaded: false,
      // ── Sync dialog ──────────────────────────────────────────
      showSyncDialog: false,
      syncData: { recipe_name: "", ingredients_text: "", allergens: [], allergen_labels: [], nutrition_per_100g: null, voorstel_gewicht: null, voorstel_afwegen: null },
      syncGewicht: false,
      gewichtBijKoppelen: false,
      // Volgde het product het recept bij het laden (server)? Ontkoppelen zet het formulier los;
      // opnieuw koppelen zet deze stand terug (klikproef 11 dec 2026, punt 11).
      volgtReceptGeladen: false,
      stuksBijKoppelen: false,
      gewichtKeuzeAntwoord: "",
      // De vraag tussen batch- en productgewicht zodra het verschil ontstaat (klikproef 10 dec).
      gewichtKeuzeLive: null,
      gewichtKeuzeGekozen: "",
      _gewichtKeuzeVolg: 0,
      _gewichtKeuzeBij: null,
      _gewichtKeuzeTimeout: null,
      _recipeZoekVolg: 0,
      syncIngredients: true,
      syncAllergens: true,
      syncNutrition: true,
      syncRecipeId: null,
      // ── Duplicate dialog ───────────────────────────────────
      showDuplicateDialog: false,
      duplicateName: "",
      duplicateCopyPrices: true,
      duplicateCopyCategories: true,
      duplicateCopyRecipe: false,
      duplicateZichtbaar: false,
      // ── Nieuw-vlag ───────────────────────────────────────────
      showAsNew: true,
      // Opgeslagen is_new_until van een bestaand, nog lopend product (anders null).
      savedIsNewUntil: null,
      // ── Form state ─────────────────────────────────────────
      saving: false,
      errors: {},
      loaded: false,
      // ── Computed getters ───────────────────────────────────
      // Native getters MOETEN hier blijven (zelfde reden als products-list/state.js):
      // Object.assign() leest via [[Get]] en zou getters tot reguliere values
      // transformeren. In state-factory-return blijven ze native.
      get btwRate() {
        if (!this.product.vat_category) return 0;
        for (var i = 0; i < this.vatCategories.length; i++) {
          if (this.vatCategories[i].id === this.product.vat_category) {
            return this.vatCategories[i].rate;
          }
        }
        return 0;
      },
      // Effectieve besteltijd = max(algemeen, product-ondergrens). Ondergrens
      // verlengt, verkort nooit.
      get effectiveCutoffDays() {
        return Math.max(this.tenantOrderCutoffDays || 0, this.product.min_order_cutoff_days || 0);
      },
      // Concreet weekdag-voorbeeld bij de effectieve besteltijd. Maandag-anker,
      // dynamisch in dagen + cutoff-tijd. Besteltijd bepaalt de vroegste datum;
      // open/dicht-dagen zijn een aparte filter (niet hier).
      get cutoffPreviewText() {
        var d = this.effectiveCutoffDays;
        if (!d || d < 1) return "";
        var res = weekdagLang((1 + d) % 7);
        if (this.tenantCutoffTime) {
          var after = weekdagLang((2 + d) % 7);
          return zin(
            gettext("Besteld op maandag v\xF3\xF3r %(tijd)s \u2192 vroegste datum %(dag)s. N\xE1 %(tijd)s \u2192 %(daarna)s."),
            { tijd: this.tenantCutoffTime, dag: res, daarna: after }
          );
        }
        return zin(gettext("Besteld op maandag \u2192 vroegste datum %(dag)s (%(aantal)s dagen later)."), { dag: res, aantal: d });
      },
      // Foutsamenvatting bovenaan: zet de errors-bag om naar een lijst
      // {field, label, message, isNonField}. DRF levert arrays (["..."]),
      // client-side soms een string - beide worden leesbare tekst.
      // Onbekende veldnaam -> ruwe naam als label (geen stille drop).
      get errorList() {
        var errs = this.errors || {};
        var out = [];
        for (var key in errs) {
          if (!Object.prototype.hasOwnProperty.call(errs, key)) continue;
          var v = errs[key];
          var msg = Array.isArray(v) ? v.join(" ") : v == null ? "" : String(v);
          var isNonField = key === "non_field_errors" || key === "detail";
          out.push({
            field: key,
            label: isNonField ? "" : PRODUCT_FIELD_LABELS[key] || key,
            message: msg,
            isNonField
          });
        }
        return out;
      },
      // De telvorm "2 van 5 nog beschikbaar". Het totaal staat er bewust bij:
      // bij doorverkoop aan de balie moet "-2 van 5" leesbaar blijven.
      get voorraadStandSuffix() {
        if (this.voorraadBeschikbaar === null) return "";
        if (this.voorraadBeschikbaar < 0) {
          return zin(gettext("van %(totaal)s, meer verkocht dan er lag"), { totaal: this.voorraadTotaal });
        }
        return zin(gettext("van %(totaal)s nog beschikbaar"), { totaal: this.voorraadTotaal });
      },
      get voorraadStandClass() {
        if (this.voorraadBeschikbaar === null) return "";
        if (this.voorraadBeschikbaar <= 0) return "is-out";
        if (this.voorraadBeschikbaar <= (this.product.low_stock_threshold || 3)) return "is-low";
        return "";
      },
      // De limiet-schuifjes dragen een afgeleide: uitzetten wist het getal, zodat
      // een uitgezette limiet nooit stilletjes blijft gelden. Dat zat eerder in
      // een @change op het vinkje; een schuifje is een knop, dus het verhuist
      // hierheen in plaats van dat het in de template blijft rondslingeren.
      toggleDailyCapacity: function() {
        this.hasDailyCapacity = !this.hasDailyCapacity;
        if (!this.hasDailyCapacity) {
          this.product.daily_capacity = null;
        }
      },
      toggleWeeklyCapacity: function() {
        this.hasWeeklyCapacity = !this.hasWeeklyCapacity;
        if (!this.hasWeeklyCapacity) {
          this.product.weekly_capacity = null;
        }
      },
      // Aanzetten vult meteen een beginstand voor: de opt-in en het ijkpunt
      // horen bij elkaar. Een product met de vlag aan en zonder stand staat op
      // nul en verdwijnt stil uit de winkel.
      toggleVoorraad: function() {
        this.product.houd_voorraad = !this.product.houd_voorraad;
        if (this.product.houd_voorraad && this.voorraadStand == null) {
          this.voorraadStand = 0;
        }
      },
      get availabilityStatusText() {
        if (this.availabilityMode === "always") {
          return gettext("Beschikbaar op alle bakdagen");
        }
        var parts = [];
        if (this.product.available_from || this.product.available_until) {
          var from = this.product.available_from || "...";
          var until = this.product.available_until || "...";
          parts.push(zin(gettext("%(van)s t/m %(tot)s"), { van: from, tot: until }));
        }
        if (this.product.available_days.length > 0) {
          var names = this.product.available_days.map(function(d) {
            return weekdagKort(d % 7);
          });
          parts.push(names.join(" + "));
        }
        return parts.join(" \u2014 ") || gettext("Geen beschikbaarheid ingesteld");
      },
      // Datum tot wanneer dit product als "nieuw" toont. Bestaand & nog lopend:
      // de opgeslagen datum; anders client-side vandaag+30 (wat opslaan zet).
      get newUntilLabel() {
        var iso = this.savedIsNewUntil || this._computeNewUntilIso();
        return this._formatDutchDate(iso);
      }
    };
  }

  // static/js/products-form/init.js
  var InitMixin = {
    init: function() {
      var self = this;
      var configEl = document.getElementById("form-config");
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
        this.tenantCutoffTime = config.tenant_cutoff_time || "";
        this.voorraadActief = config.tenant_voorraad_actief || false;
        var receptVooraf = config.recept_vooraf || null;
      }
      this.prices = this.priceCategories.map(function(pc) {
        return {
          category: pc.id,
          category_name: pc.name,
          category_slug: pc.slug,
          display_incl_vat: pc.display_incl_vat,
          source_category_id: pc.source_category_id || null,
          discount_percentage: pc.discount_percentage ? parseFloat(pc.discount_percentage) : null,
          price_incl: "",
          price_excl: "",
          is_available: true
        };
      });
      ["product.recipe", "product.weight_grams", "product.stuks_per_batch"].forEach(function(pad) {
        self.$watch(pad, function() {
          self.gewichtKeuzeVeranderd();
        });
      });
      if (!this.isNew && this.productId) {
        this._loadProduct();
      } else {
        this.loaded = true;
        if (receptVooraf) this.kiesReceptVooraf(receptVooraf);
      }
    },
    // ── Load existing product ──────────────────────────────
    _loadProduct: function() {
      var self = this;
      fetch("/api/products/manage/" + this.productId + "/", {
        credentials: "same-origin"
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Not found");
        return resp.json();
      }).then(function(data) {
        self.product.id = data.id;
        self.product.name = data.name || "";
        self.product.sku = data.sku || "";
        self.product.description = data.description || "";
        self.product.short_description = data.short_description || "";
        self.product.is_active = data.is_active;
        self.product.is_featured = data.is_featured || false;
        self.product.ingredients_text = data.ingredients_text || "";
        self.product.allergens = data.allergens || [];
        self.product.weight_grams = data.weight_grams;
        self.product.weight_display = data.weight_display || "";
        self.product.stuks_per_batch = data.stuks_per_batch;
        self.product.recept_per_batch = data.recept_per_batch || null;
        self.product.volgt_recept = !!data.volgt_recept;
        self.volgtReceptGeladen = self.product.volgt_recept;
        self.product.brievenbus_per_pakje = data.brievenbus_per_pakje;
        self.product.retourneerbaar = data.retourneerbaar !== false;
        self.product.baking_reminder_enabled = data.baking_reminder_enabled !== false;
        self.product.tip = data.tip || "";
        self.product.herkomst = data.herkomst || "";
        self.product.supplier = data.supplier || "";
        self.product.productie_soort = data.productie_soort || "";
        self.product.gang = data.gang || 1;
        self.product.gebruik = data.gebruik || "";
        self.product.waarom_de_bakker = data.waarom_de_bakker || "";
        self.product.kenmerken = data.kenmerken || [];
        self.product.vragen = data.vragen || [];
        self.product.producten_in_recept = (data.producten_in_recept || []).map(String);
        self.product.biologisch = data.biologisch === true;
        self.product.bio_landbouw = data.bio_landbouw || "";
        self.product.meer_info_url = data.meer_info_url || "";
        self.product.tags = data.tags || [];
        self.product.category_ids = data.category_ids || [];
        self.product.recipe = data.recipe;
        self.product.recipe_name = data.recipe_name;
        self.product.recipe_synced_at = data.recipe_synced_at || null;
        self.product.declaratie_mist = data.declaratie_mist || [];
        self.product.massabalans_ingredient = data.massabalans_ingredient || null;
        self.product.massabalans_ingredient_naam = data.massabalans_ingredient_naam || null;
        self.isRecipeStale = data.is_recipe_stale || false;
        self.product.vat_category = data.vat_category || self.defaultVatCategory || 0;
        self.product.parent = data.parent;
        self.product.variant_name = data.variant_name || "";
        self.product.available_from = data.available_from || "";
        self.product.available_until = data.available_until || "";
        self.product.available_days = data.available_days || [];
        self.product.min_order_cutoff_days = data.min_order_cutoff_days != null ? data.min_order_cutoff_days : null;
        self.product.daily_capacity = data.daily_capacity != null ? data.daily_capacity : null;
        self.product.low_stock_threshold = data.low_stock_threshold != null ? data.low_stock_threshold : 3;
        self.hasDailyCapacity = data.daily_capacity != null;
        self.product.weekly_capacity = data.weekly_capacity != null ? data.weekly_capacity : null;
        self.hasWeeklyCapacity = data.weekly_capacity != null;
        self.product.hide_outside_availability = data.hide_outside_availability || false;
        self.product.hide_when_sold_out = data.hide_when_sold_out || false;
        self.product.hide_from_webshop = data.hide_from_webshop || false;
        self.product.houd_voorraad = data.houd_voorraad || false;
        self._setVoorraad(data);
        self.product.period_limits = (data.period_limits || []).map(function(pl) {
          return {
            id: pl.id,
            start_date: pl.start_date || "",
            end_date: pl.end_date || "",
            capacity: pl.capacity != null ? pl.capacity : null
          };
        });
        self.product.exclude_from_production = data.exclude_from_production || false;
        self.product.is_boeking = data.is_boeking || false;
        self.product.is_digitaal = data.is_digitaal === true;
        self.product.download_bestand = data.download_bestand || "";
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
        if (data.is_new_until) {
          var today = (/* @__PURE__ */ new Date()).toISOString().slice(0, 10);
          self.showAsNew = data.is_new_until >= today;
          self.savedIsNewUntil = self.showAsNew ? data.is_new_until : null;
        } else {
          self.showAsNew = false;
          self.savedIsNewUntil = null;
        }
        if (data.image) {
          self.imagePreview = data.image;
        }
        if (data.image_secondary) {
          self.imageSecondaryPreview = data.image_secondary;
        }
        if (data.prices) {
          data.prices.forEach(function(apiPrice) {
            for (var i = 0; i < self.prices.length; i++) {
              if (self.prices[i].category === apiPrice.category) {
                self.prices[i].id = apiPrice.id;
                self.prices[i].price_incl = String(apiPrice.price_incl || "").replace(".", ",");
                self.prices[i].price_excl = String(apiPrice.price_excl || "").replace(".", ",");
                self.prices[i].is_available = apiPrice.is_available;
                break;
              }
            }
          });
        }
        self.variants = (data.variants || []).slice().sort(function(a, b) {
          var d = (a.display_order || 0) - (b.display_order || 0);
          return d !== 0 ? d : (a.variant_name || "").localeCompare(b.variant_name || "");
        });
        self.options = (data.options || []).map(function(opt) {
          var excl = parseFloat(opt.price_adjustment) || 0;
          var rate = self.btwRate;
          var incl = Math.round(excl * (1 + rate) * 100) / 100;
          return {
            id: opt.id,
            name: opt.name,
            price_adjustment: self._formatDecimal(opt.price_adjustment),
            price_adjustment_incl: incl.toFixed(2).replace(".", ","),
            is_active: opt.is_active,
            display_order: opt.display_order
          };
        });
        self.loaded = true;
        self.checkAllergenHints();
      }).catch(function() {
        showToast("error", gettext("Product laden mislukt"));
      });
    }
  };

  // static/js/products-form/save.js
  var SaveMixin = {
    save: function() {
      var self = this;
      this.errors = {};
      if (!this.product.name.trim()) {
        this.errors.name = gettext("Naam is verplicht");
        this._scrollToError();
        return;
      }
      if (!this.product.vat_category) {
        this.errors.vat_category = gettext("Kies een btw-categorie; zonder tarief kan niemand dit bestellen");
        this._scrollToError();
        return;
      }
      this.saving = true;
      var isNewUntil = null;
      if (this.showAsNew) {
        isNewUntil = this._computeNewUntilIso();
      }
      var payload = {
        name: this.product.name,
        sku: this.product.sku || "",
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
        tip: this.product.tip || "",
        herkomst: this.product.herkomst || "",
        supplier: this.product.supplier || null,
        productie_soort: this.product.productie_soort || null,
        gang: this.product.gang || 1,
        gebruik: this.product.gebruik || "",
        waarom_de_bakker: this.product.waarom_de_bakker || "",
        kenmerken: (this.product.kenmerken || []).filter(function(k) {
          return k.sleutel && k.waarde;
        }),
        vragen: (this.product.vragen || []).filter(function(v) {
          return v.vraag && v.antwoord;
        }),
        producten_in_recept: this.product.is_digitaal ? (this.product.producten_in_recept || []).map(Number) : [],
        biologisch: this.product.biologisch === true,
        bio_landbouw: this.product.bio_landbouw || "",
        meer_info_url: this.product.meer_info_url || "",
        tags: this.product.tags,
        is_active: this.product.is_active,
        is_featured: this.product.is_featured,
        is_new_until: isNewUntil,
        category_ids: this.product.category_ids,
        recipe: this.product.recipe || null,
        recipe_synced_at: this.product.recipe_synced_at || null,
        massabalans_ingredient: this.product.recipe ? null : this.product.massabalans_ingredient || null,
        vat_category: this.product.vat_category || null,
        available_from: this.product.available_from || null,
        available_until: this.product.available_until || null,
        available_days: this.product.available_days || [],
        min_order_cutoff_days: this.product.min_order_cutoff_days || null,
        daily_capacity: this.hasDailyCapacity ? this.product.daily_capacity || null : null,
        low_stock_threshold: this.product.low_stock_threshold || 3,
        weekly_capacity: this.hasWeeklyCapacity ? this.product.weekly_capacity || null : null,
        hide_outside_availability: this.product.hide_outside_availability,
        hide_when_sold_out: this.product.hide_when_sold_out,
        hide_from_webshop: this.product.hide_from_webshop,
        houd_voorraad: this.product.houd_voorraad,
        // Alleen volledig ingevulde bereiken meesturen. Nul is een aantal
        // (0 = deze periode niks verkopen), dus op null/leeg checken, niet op falsy.
        period_limits: (this.product.period_limits || []).filter(function(pl) {
          return pl.start_date && pl.end_date && pl.capacity != null && pl.capacity !== "";
        }).map(function(pl) {
          var row = { start_date: pl.start_date, end_date: pl.end_date, capacity: pl.capacity };
          if (pl.id) row.id = pl.id;
          return row;
        }),
        exclude_from_production: this.product.exclude_from_production,
        is_boeking: this.product.is_boeking,
        is_digitaal: this.product.is_digitaal === true,
        allows_custom_text: this.product.allows_custom_text,
        custom_text_fee: this.product.allows_custom_text ? this.product.custom_text_fee || null : null,
        custom_text_max_chars: this.product.allows_custom_text ? this.product.custom_text_max_chars || null : null,
        energy_kj: this.product.energy_kj,
        fat: this.product.fat,
        saturated_fat: this.product.saturated_fat,
        carbohydrates: this.product.carbohydrates,
        sugars: this.product.sugars,
        protein: this.product.protein,
        salt: this.product.salt
      };
      if (this.gewichtKeuzeAntwoord) payload.gewicht_keuze = this.gewichtKeuzeAntwoord;
      if (this.product.volgt_recept) {
        delete payload.weight_grams;
        delete payload.stuks_per_batch;
      }
      if (this.voorraadActief && this.product.houd_voorraad && this.variants.length === 0) {
        payload.voorraad_stand = this.voorraadStand != null ? this.voorraadStand : 0;
      }
      if (this.imageRemoved && !this.imageBlob) payload.image = null;
      if (this.imageSecondaryRemoved && !this.imageSecondaryBlob) payload.image_secondary = null;
      var url = this.isNew ? "/api/products/manage/" : "/api/products/manage/" + this.product.id + "/";
      var method = this.isNew ? "POST" : "PATCH";
      fetch(url, {
        method,
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify(payload)
      }).then(function(resp) {
        if (!resp.ok) {
          return resp.json().then(function(errs) {
            self.errors = errs;
            var alleenKeuze = errs && errs.gewicht_keuze && Object.keys(errs).length === 1;
            showToast("error", alleenKeuze ? gettext("Kies eerst wat klopt: het gewicht van het product of dat van de batch.") : gettext("Controleer de invoer"));
            self._scrollToError();
            throw new Error("validation");
          });
        }
        return resp.json();
      }).then(function(data) {
        self.product.id = data.id;
        self._setVoorraad(data);
        self.imageRemoved = false;
        self.imageSecondaryRemoved = false;
        var imageStep = self.imageBlob || self.imageSecondaryBlob ? self._uploadImage(data.id) : Promise.resolve();
        return imageStep.then(function() {
          return self._uploadDownload(data.id);
        }).then(function() {
          return self._savePrices(data.id);
        }).then(function() {
          return data;
        });
      }).then(function(data) {
        self.gewichtKeuzeOpgeslagen();
        showToast("success", self.isNew ? gettext("Product aangemaakt") : gettext("Product opgeslagen"));
        if (self.isNew) {
          window.location.href = "/products/" + data.id + "/bewerken/";
        }
      }).catch(function(err) {
        if (err.message !== "validation") {
          showToast("error", gettext("Opslaan mislukt"));
        }
      }).finally(function() {
        self.saving = false;
      });
    },
    _uploadImage: function(productId) {
      var formData = new FormData();
      if (this.imageBlob) {
        formData.append("image", this.imageBlob, "product.jpg");
      }
      if (this.imageSecondaryBlob) {
        formData.append("image_secondary", this.imageSecondaryBlob, "product_secondary.jpg");
      }
      return fetch("/api/products/manage/" + productId + "/", {
        method: "PATCH",
        headers: { "X-CSRFToken": this._csrfToken() },
        credentials: "same-origin",
        body: formData
      });
    },
    // De pdf van een digitaal product: los na het product, zoals de foto. Een 400
    // (geen pdf, te groot) toont de fout bij het veld en stopt het opslaan.
    _uploadDownload: function(productId) {
      var self = this;
      if (!this.downloadFile) return Promise.resolve();
      var formData = new FormData();
      formData.append("download_bestand", this.downloadFile, "download.pdf");
      return fetch("/api/products/manage/" + productId + "/", {
        method: "PATCH",
        headers: { "X-CSRFToken": this._csrfToken() },
        credentials: "same-origin",
        body: formData
      }).then(function(resp) {
        if (!resp.ok) {
          return resp.json().then(function(errs) {
            self.errors = errs;
            showToast("error", gettext("Controleer de pdf"));
            self._scrollToError();
            throw new Error("validation");
          });
        }
        return resp.json().then(function(data) {
          self.downloadFile = null;
          self.product.download_bestand = data.download_bestand || "";
        });
      });
    },
    _savePrices: function(productId) {
      var self = this;
      var token = this._csrfToken();
      var promises = [];
      this.prices.forEach(function(price) {
        var fieldName, value;
        if (price.display_incl_vat) {
          fieldName = "price_incl";
          value = price.price_incl;
        } else {
          fieldName = "price";
          value = price.price_excl;
        }
        if (value) value = String(value).replace(",", ".");
        if (!value || parseFloat(value) === 0) return;
        var pricePayload, priceUrl, priceMethod;
        if (price.id) {
          priceUrl = "/api/products/manage/" + productId + "/";
          priceMethod = "PATCH";
          var updateEntry = { id: price.id, is_available: price.is_available };
          updateEntry[fieldName] = value;
          pricePayload = { prices: [updateEntry] };
        } else {
          priceUrl = "/api/products/manage/" + productId + "/";
          priceMethod = "PATCH";
          pricePayload = { category: price.category, is_available: price.is_available };
          pricePayload[fieldName] = value;
        }
        promises.push(
          fetch(priceUrl, {
            method: priceMethod,
            headers: {
              "Content-Type": "application/json",
              "X-CSRFToken": token
            },
            credentials: "same-origin",
            body: JSON.stringify(pricePayload)
          }).then(function(resp) {
            if (!resp.ok) {
              return resp.json().then(function(err) {
                console.error("Prijs opslaan mislukt:", price.category_name, err);
                showToast("error", zin(gettext('Prijs "%(naam)s" niet opgeslagen'), { naam: price.category_name }));
              });
            }
          })
        );
      });
      return promises.length > 0 ? Promise.all(promises) : Promise.resolve();
    },
    _scrollToError: function() {
      this.$nextTick(function() {
        var el = document.querySelector(".pf-error-summary") || document.querySelector(".form-error");
        if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
      });
    },
    // Leesbare tekst voor een per-veld fout. DRF levert een array
    // (["..."]), client-side soms een string - beide -> tekst.
    errorText: function(field) {
      var v = this.errors ? this.errors[field] : null;
      if (v == null) return "";
      return Array.isArray(v) ? v.join(" ") : String(v);
    },
    // Klik in de samenvatting: scroll naar het veld (via data-error-field)
    // en focus het eerste invoerelement zodat de bakker direct kan corrigeren.
    scrollToField: function(field) {
      this.$nextTick(function() {
        var group = document.querySelector('[data-error-field="' + field + '"]');
        if (!group) return;
        group.scrollIntoView({ behavior: "smooth", block: "center" });
        var focusable = group.querySelector("input, select, textarea, button");
        if (focusable) focusable.focus();
      });
    }
  };

  // static/js/image-rotate.js
  function normalizeDegrees(degrees) {
    var n = Math.round((Number(degrees) || 0) / 90) * 90;
    return (n % 360 + 360) % 360;
  }
  function rotateBlob(blobOrFile, degrees) {
    return new Promise(function(resolve) {
      var deg = normalizeDegrees(degrees);
      if (deg === 0) {
        resolve(blobOrFile);
        return;
      }
      blobToDataUrl(blobOrFile).then(function(dataUrl) {
        if (!dataUrl) {
          resolve(blobOrFile);
          return;
        }
        var img = new Image();
        img.onload = function() {
          try {
            var swap = deg === 90 || deg === 270;
            var canvas = document.createElement("canvas");
            canvas.width = swap ? img.naturalHeight : img.naturalWidth;
            canvas.height = swap ? img.naturalWidth : img.naturalHeight;
            var ctx = canvas.getContext("2d");
            ctx.translate(canvas.width / 2, canvas.height / 2);
            ctx.rotate(deg * Math.PI / 180);
            ctx.drawImage(img, -img.naturalWidth / 2, -img.naturalHeight / 2);
            var type = blobOrFile.type || "image/png";
            var quality = type === "image/jpeg" || type === "image/webp" ? 0.92 : void 0;
            canvas.toBlob(
              function(out) {
                resolve(out || blobOrFile);
              },
              type,
              quality
            );
          } catch (e) {
            resolve(blobOrFile);
          }
        };
        img.onerror = function() {
          resolve(blobOrFile);
        };
        img.src = dataUrl;
      });
    });
  }
  function blobToDataUrl(blob) {
    return new Promise(function(resolve) {
      var reader = new FileReader();
      reader.onload = function() {
        resolve(reader.result);
      };
      reader.onerror = function() {
        resolve("");
      };
      try {
        reader.readAsDataURL(blob);
      } catch (e) {
        resolve("");
      }
    });
  }

  // static/js/products-form/image.js
  var ImageMixin = {
    handleImageUpload: function(event) {
      var file = event.target.files[0];
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) {
        showToast("error", gettext("Afbeelding mag maximaal 5 MB zijn"));
        return;
      }
      var self = this;
      self.imageBlob = file;
      self.imageRemoved = false;
      var reader = new FileReader();
      reader.onload = function(e) {
        self.imagePreview = e.target.result;
      };
      reader.readAsDataURL(file);
    },
    removeImage: function() {
      this.imagePreview = null;
      this.imageBlob = null;
      this.imageRemoved = true;
    },
    rotateImage: function(direction) {
      this._rotateImageField("imageBlob", "imagePreview", direction);
    },
    // ── Secondary image handling ────────────────────────
    handleSecondImageUpload: function(event) {
      var file = event.target.files[0];
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) {
        showToast("error", gettext("Afbeelding mag maximaal 5 MB zijn"));
        return;
      }
      var self = this;
      self.imageSecondaryBlob = file;
      self.imageSecondaryRemoved = false;
      var reader = new FileReader();
      reader.onload = function(e) {
        self.imageSecondaryPreview = e.target.result;
      };
      reader.readAsDataURL(file);
    },
    removeSecondImage: function() {
      this.imageSecondaryPreview = null;
      this.imageSecondaryBlob = null;
      this.imageSecondaryRemoved = true;
    },
    rotateSecondImage: function(direction) {
      this._rotateImageField("imageSecondaryBlob", "imageSecondaryPreview", direction);
    },
    // ── Rotatie (niveau 1, familie A) ────────────────────
    // Draait de huidige foto van een veld 90 graden en vervangt de upload-blob.
    // Heeft het veld nog geen blob (bestaande foto in edit-modus), dan wordt de
    // huidige preview-URL eerst als blob opgehaald (same-origin /media, geen CORS).
    // De helper is fail-closed: bij een decode-fout blijft de originele blob staan.
    _rotateImageField: function(blobKey, previewKey, direction) {
      var self = this;
      var source = self[blobKey] ? Promise.resolve(self[blobKey]) : fetch(self[previewKey]).then(function(r) {
        return r.blob();
      });
      source.then(function(blob) {
        return rotateBlob(blob, direction);
      }).then(function(rotated) {
        self[blobKey] = rotated;
        return blobToDataUrl(rotated);
      }).then(function(dataUrl) {
        if (dataUrl) self[previewKey] = dataUrl;
      }).catch(function() {
        showToast("error", gettext("Afbeelding kon niet worden bewerkt"));
      });
    }
  };

  // static/js/products-form/recipe.js
  var RecipeMixin = {
    searchRecipe: function() {
      var self = this;
      clearTimeout(this._recipeTimeout);
      var delay = this.recipeQuery.length === 0 ? 0 : 300;
      this._recipeTimeout = setTimeout(function() {
        var volg = ++self._recipeZoekVolg;
        self.recipeSearching = true;
        fetch("/recipes/api/recipes/?q=" + encodeURIComponent(self.recipeQuery), {
          credentials: "same-origin"
        }).then(function(resp) {
          return resp.json();
        }).then(function(data) {
          if (volg === self._recipeZoekVolg) self.recipeResults = data;
        }).catch(function() {
          if (volg === self._recipeZoekVolg) self.recipeResults = [];
        }).finally(function() {
          if (volg === self._recipeZoekVolg) self.recipeSearching = false;
        });
      }, delay);
    },
    // "Product koppelen" vanaf een recept (?recept=<id>, klikproef 9 dec): de server gaf id en
    // naam (alleen eigen bakkerij); kies het zoals in "Recept zoeken", met de gegevens van de zoek-API.
    kiesReceptVooraf: function(vooraf) {
      var self = this;
      return fetch("/recipes/api/recipes/?q=" + encodeURIComponent(vooraf.name), { credentials: "same-origin" }).then(function(resp) {
        return resp.ok ? resp.json() : [];
      }).catch(function() {
        return [];
      }).then(function(data) {
        var gevonden = (data || []).filter(function(r) {
          return r.id === vooraf.id;
        })[0];
        self.selectRecipe(gevonden || vooraf);
      });
    },
    closeRecipeDropdown: function() {
      ++this._recipeZoekVolg;
      this.recipeResults = [];
    },
    selectRecipe: function(recipe) {
      var self = this;
      this.product.recipe = recipe.id;
      this.product.volgt_recept = !!this.volgtReceptGeladen;
      this.product.recipe_name = recipe.name;
      this.recipeQuery = "";
      ++this._recipeZoekVolg;
      this.recipeResults = [];
      var zonderGewicht = !this.product.weight_grams && !(this.variants && this.variants.length);
      this.gewichtBijKoppelen = !recipe.batch_invoer && zonderGewicht;
      this.stuksBijKoppelen = !!recipe.batch_invoer && zonderGewicht;
      this.syncRecipeId = recipe.id;
      this.syncData = {
        recipe_name: recipe.name,
        ingredients_text: recipe.ingredients_text || "",
        allergens: recipe.allergens || [],
        allergen_labels: recipe.allergen_labels || [],
        nutrition_per_100g: null,
        voorstel_gewicht: recipe.voorstel_gewicht || null,
        voorstel_afwegen: recipe.voorstel_afwegen || null
      };
      this.syncGewicht = this.gewichtVoorstelAan();
      this.syncIngredients = true;
      this.syncAllergens = true;
      this.syncNutrition = true;
      fetch("/recipes/api/calculate/" + recipe.id + "/", { credentials: "same-origin" }).then(function(resp) {
        return resp.ok ? resp.json() : null;
      }).then(function(data) {
        if (data && data.nutrition_per_100g) {
          self.syncData.nutrition_per_100g = data.nutrition_per_100g;
        }
      }).catch(function() {
      });
      this.showSyncDialog = true;
    },
    // Grondstof voor de massabalans: alleen zonder recept. Zoekt actieve ingrediënten via de
    // bestaande autocomplete en laat de suggestie "nieuw ingrediënt" (id null) weg.
    searchGrondstof: function() {
      var self = this;
      clearTimeout(this._grondstofTimeout);
      if (this.grondstofQuery.trim().length < 2) {
        this.grondstofResults = [];
        return;
      }
      this._grondstofTimeout = setTimeout(function() {
        fetch("/recipes/api/ingredients/?q=" + encodeURIComponent(self.grondstofQuery), {
          credentials: "same-origin"
        }).then(function(resp) {
          return resp.ok ? resp.json() : [];
        }).then(function(data) {
          self.grondstofResults = (data || []).filter(function(i) {
            return i.id;
          });
        }).catch(function() {
          self.grondstofResults = [];
        });
      }, 300);
    },
    selectGrondstof: function(ingredient) {
      this.product.massabalans_ingredient = ingredient.id;
      this.product.massabalans_ingredient_naam = ingredient.name;
      this.grondstofQuery = "";
      this.grondstofResults = [];
    },
    wisGrondstof: function() {
      this.product.massabalans_ingredient = null;
      this.product.massabalans_ingredient_naam = null;
    },
    /** De vraag naar het gewicht in het receptblok: na koppelen zonder gewicht, of bij een fout. */
    gewichtBijKoppelenTonen: function() {
      return !!this.product.recipe && (!!this.gewichtBijKoppelen || !!(this.errors && this.errors.weight_grams));
    },
    /** De vraag naar de stuks uit één batch: na koppelen per batch zonder gewicht, of bij een fout. */
    stuksBijKoppelenTonen: function() {
      return !!this.product.recipe && (!!this.stuksBijKoppelen || !!(this.errors && this.errors.stuks_per_batch));
    },
    /**
     * Vraag de server of gewicht en batch nu een keuze vragen. Het formulier toont de vraag zodra
     * recept, gewicht of stuks veranderen, niet pas na een geweigerde opslag (klikproef 10 dec
     * 2026). Alleen het antwoord op de laatste vraag telt.
     */
    vraagGewichtKeuze: function() {
      var self = this;
      var volg = ++this._gewichtKeuzeVolg;
      if (!this.product.recipe) {
        this.gewichtKeuzeLive = null;
        return Promise.resolve(null);
      }
      var q = new URLSearchParams();
      if (!this.isNew && this.product.id) q.set("product", this.product.id);
      if (this.product.weight_grams) q.set("gewicht", this.product.weight_grams);
      if (this.product.stuks_per_batch) q.set("stuks", this.product.stuks_per_batch);
      return fetch("/recipes/api/recipes/" + this.product.recipe + "/gewicht-keuze/?" + q.toString(), {
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.ok ? resp.json() : null;
      }).catch(function() {
        return null;
      }).then(function(data) {
        if (volg !== self._gewichtKeuzeVolg) return null;
        self.gewichtKeuzeLive = data ? data.gewicht_keuze : null;
        return self.gewichtKeuzeLive;
      });
    },
    /**
     * Recept, gewicht of stuks veranderd: een eerdere keuze geldt niet meer (behalve de
     * verandering die de keuze zelf maakte) en de vraag wordt opnieuw gesteld.
     */
    gewichtKeuzeVeranderd: function() {
      var self = this;
      var bij = this._gewichtKeuzeBij;
      var nu = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
      if (bij && String(bij) === String(nu)) return;
      this._gewichtKeuzeBij = null;
      this.gewichtKeuzeAntwoord = "";
      this.gewichtKeuzeGekozen = "";
      if (this.errors && this.errors.gewicht_keuze) {
        var rest = Object.assign({}, this.errors);
        delete rest.gewicht_keuze;
        this.errors = rest;
      }
      clearTimeout(this._gewichtKeuzeTimeout);
      this._gewichtKeuzeTimeout = setTimeout(function() {
        self.vraagGewichtKeuze();
      }, 300);
    },
    /**
     * De vraag als gewicht en batch niet bij elkaar passen: van de server zodra het verschil
     * ontstaat, of uit een geweigerde opslag (400, `gewicht_keuze`). De bakker kiest, er
     * verandert niets stil (productowner 10 dec 2026). Geeft {gewicht, batch_gewicht, stuks_voorstel}
     * als getallen, of null (ook als er al gekozen is).
     */
    gewichtKeuze: function() {
      if (this.gewichtKeuzeGekozen) return null;
      var k = this.errors && this.errors.gewicht_keuze || this.gewichtKeuzeLive;
      if (!k || typeof k !== "object") return null;
      var getal = function(v) {
        var n = parseInt(Array.isArray(v) ? v[0] : v, 10);
        return isNaN(n) ? null : n;
      };
      return { gewicht: getal(k.gewicht), batch_gewicht: getal(k.batch_gewicht), stuks_voorstel: getal(k.stuks_voorstel) };
    },
    gewichtKeuzeVraag: function() {
      var k = this.gewichtKeuze();
      if (!k) return "";
      return zin(
        gettext("Je batch geeft %(batch)s g per stuk, %(naam)s is %(gewicht)s g. Wat klopt?"),
        { batch: k.batch_gewicht, naam: this.product.name, gewicht: k.gewicht }
      );
    },
    gewichtKeuzeBatch: function() {
      var k = this.gewichtKeuze();
      return k ? zin(gettext("Het product wordt %(batch)s g"), { batch: k.batch_gewicht }) : "";
    },
    gewichtKeuzeStuk: function() {
      var k = this.gewichtKeuze();
      if (!k) return "";
      return k.stuks_voorstel ? zin(gettext("Het product blijft %(gewicht)s g, een batch geeft dan %(stuks)s stuks"), { gewicht: k.gewicht, stuks: k.stuks_voorstel }) : zin(gettext("Het product blijft %(gewicht)s g"), { gewicht: k.gewicht });
    },
    /**
     * "batch": het gewicht wordt wat de batch geeft; "stuk": het product houdt zijn gewicht en
     * het getypte aantal, en rekent per stuk. Kiezen vult het formulier, Opslaan bewaart het,
     * zoals elk ander veld (klikproef 10 dec 2026: de keuze sloeg meteen op).
     */
    kiesGewicht: function(keuze) {
      var k = this.gewichtKeuze();
      if (!k) return false;
      if (this.errors && this.errors.gewicht_keuze) {
        var rest = Object.assign({}, this.errors);
        delete rest.gewicht_keuze;
        this.errors = rest;
      }
      if (keuze === "batch") {
        this.product.weight_grams = k.batch_gewicht;
        this.gewichtKeuzeGekozen = zin(gettext("Gekozen: het product wordt %(batch)s g. Sla op om het te bewaren."), { batch: k.batch_gewicht });
      } else {
        this.gewichtKeuzeAntwoord = "stuk";
        this.gewichtKeuzeGekozen = zin(gettext("Gekozen: het product blijft %(gewicht)s g en wordt per stuk afgewogen. Sla op om het te bewaren."), { gewicht: k.gewicht });
      }
      this._gewichtKeuzeBij = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
      return true;
    },
    /** Na opslaan geldt de keuze; een volgende verandering vraagt opnieuw. */
    gewichtKeuzeOpgeslagen: function() {
      this.gewichtKeuzeAntwoord = "";
      this.gewichtKeuzeGekozen = "";
      this.gewichtKeuzeLive = null;
      this._gewichtKeuzeBij = [this.product.recipe, this.product.weight_grams, this.product.stuks_per_batch];
    },
    unlinkRecipe: function() {
      this.gewichtBijKoppelen = false;
      this.stuksBijKoppelen = false;
      this.product.recipe = null;
      this.product.recipe_name = null;
      this.product.volgt_recept = false;
      this.product.recipe_synced_at = null;
      this.isRecipeStale = false;
    }
  };

  // static/js/products-form/allergens.js
  function termKomtVoor(tekst, term) {
    if (term.length > 3) return tekst.indexOf(term) !== -1;
    var letter = "\\p{L}";
    var uit = new RegExp("(^|[^" + letter + "])" + term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![" + letter + "])", "u");
    return uit.test(tekst);
  }
  var AllergensMixin = {
    toggleAllergen: function(code) {
      var idx = this.product.allergens.indexOf(code);
      if (idx === -1) {
        this.product.allergens.push(code);
      } else {
        this.product.allergens.splice(idx, 1);
      }
      this.checkAllergenHints();
    },
    /** De namen bij `product.declaratie_mist` (codes van de server) in de taal van het scherm (1a). */
    declaratieMistNamen: function() {
      var self = this;
      return (this.product.declaratie_mist || []).map(function(code) {
        var a = (self.allergens || []).filter(function(x) {
          return x.code === code;
        })[0];
        return a ? a.label : code;
      });
    },
    isAllergenSelected: function(code) {
      return this.product.allergens.indexOf(code) !== -1;
    },
    checkAllergenHints: function() {
      var text = (this.product.ingredients_text || "").toLowerCase();
      if (!text) {
        this.allergenHints = [];
        return;
      }
      var hintsEl = document.getElementById("allergen-hints-data");
      if (!hintsEl) {
        this.allergenHints = [];
        return;
      }
      var hintsMap = JSON.parse(hintsEl.textContent);
      var self = this;
      var hints = [];
      Object.keys(hintsMap).forEach(function(code) {
        if (self.product.allergens.indexOf(code) !== -1) return;
        var terms = hintsMap[code];
        for (var i = 0; i < terms.length; i++) {
          if (termKomtVoor(text, terms[i].toLowerCase())) {
            var label = "";
            for (var j = 0; j < self.allergens.length; j++) {
              if (self.allergens[j].code === code) {
                label = self.allergens[j].label;
                break;
              }
            }
            if (label) hints.push(label);
            break;
          }
        }
      });
      this.allergenHints = hints;
    }
  };

  // static/js/products-form/fields.js
  var FieldsMixin = {
    addTag: function() {
      var tag = this.tagInput.trim();
      if (tag && this.product.tags.indexOf(tag) === -1) {
        this.product.tags.push(tag);
      }
      this.tagInput = "";
    },
    removeTag: function(idx) {
      this.product.tags.splice(idx, 1);
    },
    // ── Beschikbaarheid ──────────────────────────────────────
    _initAvailabilityMode: function() {
      var hasFrom = !!this.product.available_from;
      var hasUntil = !!this.product.available_until;
      var hasDays = this.product.available_days.length > 0;
      if (hasFrom || hasUntil) {
        this.availabilityMode = "season";
        this.seasonDaysEnabled = hasDays;
      } else if (hasDays) {
        this.availabilityMode = "days";
      } else {
        this.availabilityMode = "always";
      }
    },
    setAvailabilityMode: function(mode) {
      this.availabilityMode = mode;
      if (mode === "always") {
        this.product.available_from = "";
        this.product.available_until = "";
        this.product.available_days = [];
        this.seasonDaysEnabled = false;
      } else if (mode === "days") {
        this.product.available_from = "";
        this.product.available_until = "";
      } else if (mode === "season") {
        if (!this.seasonDaysEnabled) {
          this.product.available_days = [];
        }
      }
    },
    toggleDay: function(dayNumber) {
      var idx = this.product.available_days.indexOf(dayNumber);
      if (idx === -1) {
        this.product.available_days.push(dayNumber);
        this.product.available_days.sort();
      } else {
        this.product.available_days.splice(idx, 1);
      }
    },
    // ── Eenmalige periode-limieten ─────────────────────────
    addPeriodLimit: function() {
      this.product.period_limits.push({ start_date: "", end_date: "", capacity: null });
    },
    removePeriodLimit: function(idx) {
      this.product.period_limits.splice(idx, 1);
    },
    // availabilityStatusText getter zit in state.js (Object.assign ondersteunt geen getter-mixing)
    // ── Categories ─────────────────────────────────────────
    toggleCategory: function(catId) {
      var idx = this.product.category_ids.indexOf(catId);
      if (idx === -1) {
        this.product.category_ids.push(catId);
      } else {
        this.product.category_ids.splice(idx, 1);
      }
    },
    isCategorySelected: function(catId) {
      return this.product.category_ids.indexOf(catId) !== -1;
    }
  };

  // static/js/products-form/variants.js
  var VariantsMixin = {
    openVariantAdd: function() {
      this._collapseBlocks();
      this.showVariantAdd = true;
      this.newVariant = { variant_name: "", sku: "" };
    },
    cancelVariantAdd: function() {
      this.showVariantAdd = false;
    },
    saveVariant: function() {
      if (!this.newVariant.variant_name.trim()) {
        showToast("error", gettext("Variant naam is verplicht"));
        return;
      }
      var self = this;
      var payload = {
        name: this.product.name,
        variant_name: this.newVariant.variant_name,
        sku: this.newVariant.sku || "",
        parent: this.product.id || this.productId,
        vat_category: this.product.vat_category || null,
        display_order: this.variants.length,
        is_active: true
      };
      fetch("/api/products/manage/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify(payload)
      }).then(function(resp) {
        if (!resp.ok) {
          return resp.json().then(function(body) {
            var reden = body && body.parent ? String(body.parent[0] || body.parent) : "";
            throw new Error(reden || "Failed");
          });
        }
        return resp.json();
      }).then(function(data) {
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
        showToast("success", gettext("Variant toegevoegd"));
      }).catch(function(err) {
        var reden = err && err.message && err.message !== "Failed" ? err.message : "";
        showToast("error", reden || gettext("Variant toevoegen mislukt"));
      });
    },
    confirmDeleteVariant: function(variant) {
      var self = this;
      showConfirm({
        title: gettext("Variant verwijderen"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt verwijderen?"), { naam: variant.variant_name }),
        confirmText: pgettext("definitief verwijderen", "Verwijderen"),
        danger: true,
        onConfirm: function() {
          fetch("/api/products/manage/" + variant.id + "/", {
            method: "DELETE",
            headers: { "X-CSRFToken": self._csrfToken() },
            credentials: "same-origin"
          }).then(function(resp) {
            if (resp.ok || resp.status === 204) {
              self.variants = self.variants.filter(function(v) {
                return v.id !== variant.id;
              });
              if (self.editingVariantId === variant.id) self.editingVariantId = null;
              showToast("success", gettext("Variant verwijderd"));
            }
          }).catch(function() {
            showToast("error", gettext("Verwijderen mislukt"));
          });
        }
      });
    },
    // ── Bewerken (COMMIT_5) ─────────────────────────────────
    editVariant: function(variant) {
      this._collapseBlocks();
      var self = this;
      fetch("/api/products/manage/" + variant.id + "/", { credentials: "same-origin" }).then(function(resp) {
        if (!resp.ok) throw new Error("Not found");
        return resp.json();
      }).then(function(data) {
        self.editingVariantId = variant.id;
        self.editingVariant = {
          variant_name: data.variant_name || "",
          sku: data.sku || "",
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
      }).catch(function() {
        showToast("error", gettext("Variant laden mislukt"));
      });
    },
    toggleVariantVoorraad: function() {
      var v = this.editingVariant;
      v.houd_voorraad = !v.houd_voorraad;
      if (v.houd_voorraad && v.voorraad_stand == null) v.voorraad_stand = 0;
    },
    // Zelfde telvorm als het voorraadblok: "2 van 5 nog beschikbaar". Een
    // methode, geen getter: Object.assign in index.js zou een getter bij het
    // samenvoegen al evalueren, zonder component-state.
    variantVoorraadTekst: function() {
      var v = this.editingVariant;
      if (v.voorraad_beschikbaar == null) return "";
      if (v.voorraad_beschikbaar < 0) {
        return zin(gettext("%(beschikbaar)s van %(totaal)s, meer verkocht dan er lag"), { beschikbaar: v.voorraad_beschikbaar, totaal: v.voorraad_totaal });
      }
      return zin(gettext("%(beschikbaar)s van %(totaal)s nog beschikbaar"), { beschikbaar: v.voorraad_beschikbaar, totaal: v.voorraad_totaal });
    },
    cancelVariantEdit: function() {
      this.editingVariantId = null;
      this.variantPriceRows = [];
    },
    saveVariantEdit: function() {
      var self = this;
      var id = this.editingVariantId;
      if (!id) return;
      this.savingVariant = true;
      var token = this._csrfToken();
      var base = "/api/products/manage/" + id + "/";
      var metaPayload = {
        weight_grams: this.editingVariant.weight_grams || null,
        stuks_per_batch: parseInt(this.editingVariant.stuks_per_batch, 10) || null,
        display_order: this.editingVariant.display_order || 0,
        is_active: this.editingVariant.is_active
      };
      if (this.editingVariant.volgt_recept) {
        delete metaPayload.weight_grams;
        delete metaPayload.stuks_per_batch;
      }
      if (this.voorraadActief) {
        metaPayload.houd_voorraad = this.editingVariant.houd_voorraad;
        if (this.editingVariant.houd_voorraad) {
          metaPayload.voorraad_stand = this.editingVariant.voorraad_stand != null ? this.editingVariant.voorraad_stand : 0;
        }
      }
      fetch(base, {
        method: "PATCH",
        headers: { "Content-Type": "application/json", "X-CSRFToken": token },
        credentials: "same-origin",
        body: JSON.stringify(metaPayload)
      }).then(function(resp) {
        if (!resp.ok) {
          return resp.json().then(function(body) {
            var velden = body || {};
            var eerste = velden.voorraad_stand || velden.houd_voorraad || null;
            throw new Error(eerste ? String(eerste[0] || eerste) : "meta");
          });
        }
        var entries = self._buildVariantPricePayload();
        if (!entries.length) return null;
        return fetch(base, {
          method: "PATCH",
          headers: { "Content-Type": "application/json", "X-CSRFToken": token },
          credentials: "same-origin",
          body: JSON.stringify({ prices: entries })
        });
      }).then(function(resp) {
        if (resp && !resp.ok) throw new Error("prices");
        return self._refreshVariantRow(id);
      }).then(function() {
        self.editingVariantId = null;
        self.variantPriceRows = [];
        showToast("success", gettext("Variant opgeslagen"));
      }).catch(function(err) {
        var reden = err && err.message && err.message !== "meta" && err.message !== "prices" ? err.message : "";
        showToast("error", reden || gettext("Variant opslaan mislukt"));
      }).finally(function() {
        self.savingVariant = false;
      });
    },
    // ── Herordenen #8 (spiegelt moveOption) ─────────────────
    moveVariant: function(idx, dir) {
      var newIdx = idx + dir;
      if (newIdx < 0 || newIdx >= this.variants.length) return;
      var temp = this.variants[idx];
      this.variants.splice(idx, 1);
      this.variants.splice(newIdx, 0, temp);
      var self = this;
      var token = this._csrfToken();
      this.variants.forEach(function(v, i) {
        if (v.id) {
          v.display_order = i;
          fetch("/api/products/manage/" + v.id + "/", {
            method: "PATCH",
            headers: { "Content-Type": "application/json", "X-CSRFToken": token },
            credentials: "same-origin",
            body: JSON.stringify({ display_order: i })
          });
        }
      });
    },
    // ── Helpers ─────────────────────────────────────────────
    _vatRate: function(vatId) {
      if (!vatId) return 0;
      for (var i = 0; i < this.vatCategories.length; i++) {
        if (this.vatCategories[i].id === vatId) return this.vatCategories[i].rate;
      }
      return 0;
    },
    _refreshVariantRow: function(id) {
      var self = this;
      return fetch("/api/products/manage/" + id + "/", { credentials: "same-origin" }).then(function(resp) {
        if (!resp.ok) throw new Error("refresh");
        return resp.json();
      }).then(function(data) {
        var listRow = null;
        for (var i = 0; i < self.variants.length; i++) {
          if (self.variants[i].id === id) {
            listRow = self.variants[i];
            break;
          }
        }
        if (!listRow) return;
        listRow.weight_grams = data.weight_grams;
        listRow.weight_display = data.weight_display;
        listRow.display_order = data.display_order;
        var def = (data.prices || []).filter(function(p) {
          return p.is_default;
        })[0];
        listRow.default_price = def ? def.price_excl : null;
        listRow.default_price_incl = def ? def.price_incl : null;
        listRow.display_incl_vat = def ? def.display_incl_vat : true;
      });
    }
  };

  // static/js/products-form/variant-prices.js
  var VariantPricesMixin = {
    /** Bouw één rij per ACTIEVE prijscategorie (niet alleen die met een prijs),
     *  zodat de variant-editor dezelfde categorieën toont als product/opties.
     *  De variant-API-prijzen (eigen of geërfd) worden er per categorie ingevuld;
     *  categorieën zonder prijs verschijnen als lege "overgenomen"-rij. */
    _buildVariantPriceRows: function(apiPrices) {
      var byCat = {};
      (apiPrices || []).forEach(function(p) {
        byCat[p.category] = p;
      });
      return (this.priceCategories || []).map(function(pc) {
        var p = byCat[pc.id] || {};
        var isOwn = !!p.id;
        var inclVat = p.display_incl_vat != null ? p.display_incl_vat : pc.display_incl_vat;
        return {
          id: p.id || null,
          category: pc.id,
          category_name: p.category_name || pc.name,
          display_incl_vat: inclVat,
          source_category_name: p.source_category_name || null,
          discount_percentage: p.discount_percentage || null,
          price_incl: String(p.price_incl || "").replace(".", ","),
          price_excl: String(p.price_excl || "").replace(".", ","),
          is_available: p.is_available !== false,
          // aan/uit per categorie (default aan)
          inherited: !isOwn,
          // huidige staat: erft (grijs) of eigen (wit)
          _origOwn: isOwn
          // had bij laden een eigen prijs (voor revert-detectie)
        };
      });
    },
    /** "Eigen prijs instellen": neem de geerfde waarde over als startpunt. */
    setVariantOwn: function(idx) {
      this.variantPriceRows[idx].inherited = false;
    },
    /** "Overnemen van product": terug naar erven (wordt bij opslaan gewist). */
    inheritVariantPrice: function(idx) {
      this.variantPriceRows[idx].inherited = true;
    },
    variantCalcFromIncl: function(idx) {
      var row = this.variantPriceRows[idx];
      var rate = this.editingVariantBtwRate;
      var incl = parseFloat(String(row.price_incl || "").replace(",", ".")) || 0;
      var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
      row.price_excl = excl.toFixed(2).replace(".", ",");
    },
    variantCalcFromExcl: function(idx) {
      var row = this.variantPriceRows[idx];
      var rate = this.editingVariantBtwRate;
      var excl = parseFloat(String(row.price_excl || "").replace(",", ".")) || 0;
      row.price_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace(".", ",");
    },
    /** Bouw de prijs-payload-entries voor de PATCH. Net als bij opties: elke
     *  categorie toont/bewaart gewoon zijn eigen prijs (geen erf-model meer in
     *  de UI). Een rij telt mee als er een bedrag is OF de categorie uit staat;
     *  leeg + actief = niets opslaan. incl-categorieen sturen price_incl als bron. */
    _buildVariantPricePayload: function() {
      var entries = [];
      this.variantPriceRows.forEach(function(row) {
        var fieldName = row.display_incl_vat ? "price_incl" : "price";
        var raw = String((row.display_incl_vat ? row.price_incl : row.price_excl) || "").replace(",", ".");
        var hasValue = raw !== "" && !isNaN(parseFloat(raw));
        if (!hasValue && row.is_available) return;
        var entry = { category: row.category, is_available: row.is_available };
        entry[fieldName] = hasValue ? raw : "0";
        entries.push(entry);
      });
      return entries;
    }
  };

  // static/js/products-form/options.js
  var OptionsMixin = {
    /** Klap alle prijs/bewerk-blokken (optie + variant + toevoeg-formulieren)
     *  dicht, zodat er nooit meer dan één tegelijk open staat (overzicht). */
    _collapseBlocks: function() {
      this.editingOptionId = null;
      this.optionPriceRows = [];
      this.editingVariantId = null;
      this.variantPriceRows = [];
      this.showOptionAdd = false;
      this.showVariantAdd = false;
    },
    openOptionAdd: function() {
      this._collapseBlocks();
      this.showOptionAdd = true;
      this.newOption = { name: "", price_adjustment: "0,00" };
    },
    cancelOptionAdd: function() {
      this.showOptionAdd = false;
    },
    saveOption: function() {
      if (!this.newOption.name.trim()) {
        showToast("error", gettext("Optie naam is verplicht"));
        return;
      }
      var self = this;
      var productId = this.product.id || this.productId;
      if (!productId) {
        showToast("error", gettext("Sla het product eerst op"));
        return;
      }
      var priceAdj = this.newOption.price_adjustment.replace(",", ".");
      fetch("/api/products/manage/" + productId + "/options/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify({
          name: this.newOption.name,
          price_adjustment: priceAdj,
          is_active: true,
          display_order: this.options.length
        })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Failed");
        return resp.json();
      }).then(function(data) {
        var excl = parseFloat(data.price_adjustment) || 0;
        var rate = self.btwRate;
        var incl = Math.round(excl * (1 + rate) * 100) / 100;
        self.options.push({
          id: data.id,
          name: data.name,
          price_adjustment: self._formatDecimal(data.price_adjustment),
          price_adjustment_incl: incl.toFixed(2).replace(".", ","),
          is_active: data.is_active,
          display_order: data.display_order
        });
        self.showOptionAdd = false;
        showToast("success", gettext("Optie toegevoegd"));
      }).catch(function() {
        showToast("error", gettext("Optie toevoegen mislukt"));
      });
    },
    toggleOptionActive: function(opt) {
      var self = this;
      var productId = this.product.id || this.productId;
      fetch("/api/products/manage/" + productId + "/options/" + opt.id + "/", {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify({ is_active: !opt.is_active })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Failed");
        return resp.json();
      }).then(function(data) {
        opt.is_active = data.is_active;
      }).catch(function() {
        showToast("error", gettext("Status wijzigen mislukt"));
      });
    },
    confirmDeleteOption: function(idx) {
      var self = this;
      var opt = this.options[idx];
      showConfirm({
        title: gettext("Optie verwijderen"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt verwijderen?"), { naam: opt.name }),
        confirmText: pgettext("definitief verwijderen", "Verwijderen"),
        danger: true,
        onConfirm: function() {
          if (!opt.id) {
            self.options.splice(idx, 1);
            showToast("success", gettext("Optie verwijderd"));
            return;
          }
          var productId = self.product.id || self.productId;
          fetch("/api/products/manage/" + productId + "/options/" + opt.id + "/", {
            method: "DELETE",
            headers: { "X-CSRFToken": self._csrfToken() },
            credentials: "same-origin"
          }).then(function(resp) {
            if (resp.ok || resp.status === 204) {
              self.options.splice(idx, 1);
              showToast("success", gettext("Optie verwijderd"));
            }
          }).catch(function() {
            showToast("error", gettext("Verwijderen mislukt"));
          });
        }
      });
    },
    moveOption: function(idx, dir) {
      var newIdx = idx + dir;
      if (newIdx < 0 || newIdx >= this.options.length) return;
      var temp = this.options[idx];
      this.options.splice(idx, 1);
      this.options.splice(newIdx, 0, temp);
      var self = this;
      var productId = this.product.id || this.productId;
      if (!productId) return;
      this.options.forEach(function(o, i) {
        if (o.id) {
          fetch("/api/products/manage/" + productId + "/options/" + o.id + "/", {
            method: "PATCH",
            headers: {
              "Content-Type": "application/json",
              "X-CSRFToken": self._csrfToken()
            },
            credentials: "same-origin",
            body: JSON.stringify({ display_order: i })
          });
        }
      });
    },
    // ── Prijzen per prijscategorie (COMMIT_6) ───────────────
    // Spiegelt de variant-prijs-editor: klap open per optie, laad de matrix
    // uit de category-prices API, sync incl/excl per cel, post terug.
    _optionPriceUrl: function(optionId) {
      var productId = this.product.id || this.productId;
      return "/api/products/manage/" + productId + "/options/" + optionId + "/category-prices/";
    },
    /** Map de API-matrix naar bewerkbare rijen. Elke categorie toont altijd het
     *  effectieve bedrag in het vak (komma-notatie), geen lege velden en geen
     *  verstopte terugval: een categorie zonder eigen rij krijgt het
     *  standaardbedrag ingevuld. Wat in het vak staat, is wat de klant betaalt. */
    _buildOptionPriceRows: function(categories) {
      return (categories || []).map(function(c) {
        return {
          category: c.category,
          category_name: c.category_name,
          display_incl_vat: c.display_incl_vat,
          is_available: c.is_available,
          price_incl: String(c.price_incl || "0").replace(".", ","),
          price_excl: String(c.price_excl || "0").replace(".", ",")
        };
      });
    },
    openOptionPrices: function(opt) {
      if (!opt.id) {
        showToast("error", gettext("Sla het product eerst op"));
        return;
      }
      this._collapseBlocks();
      var self = this;
      fetch(this._optionPriceUrl(opt.id), { credentials: "same-origin" }).then(function(resp) {
        if (!resp.ok) throw new Error("load");
        return resp.json();
      }).then(function(data) {
        self.editingOptionId = opt.id;
        self.optionPriceRows = self._buildOptionPriceRows(data.categories);
      }).catch(function() {
        showToast("error", gettext("Optieprijzen laden mislukt"));
      });
    },
    cancelOptionPrices: function() {
      this.editingOptionId = null;
      this.optionPriceRows = [];
    },
    optionPriceCalcFromIncl: function(idx) {
      var row = this.optionPriceRows[idx];
      var rate = this.btwRate;
      var incl = parseFloat(String(row.price_incl || "").replace(",", ".")) || 0;
      var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
      row.price_excl = excl.toFixed(2).replace(".", ",");
    },
    optionPriceCalcFromExcl: function(idx) {
      var row = this.optionPriceRows[idx];
      var rate = this.btwRate;
      var excl = parseFloat(String(row.price_excl || "").replace(",", ".")) || 0;
      var incl = Math.round(excl * (1 + rate) * 100) / 100;
      row.price_incl = incl.toFixed(2).replace(".", ",");
    },
    /** Rijen voor de PUT: een rij telt mee als er een bedrag is OF de categorie
     *  expliciet uit staat. Leeg + beschikbaar = B1-terugval (geen rij). */
    _buildOptionPricePayload: function() {
      var entries = [];
      this.optionPriceRows.forEach(function(row) {
        var raw = String(row.price_excl || "").replace(",", ".");
        var hasValue = raw !== "" && !isNaN(parseFloat(raw));
        if (!hasValue && row.is_available) return;
        entries.push({
          category: row.category,
          price_excl: hasValue ? raw : "0",
          is_available: row.is_available
        });
      });
      return entries;
    },
    saveOptionPrices: function() {
      var self = this;
      var id = this.editingOptionId;
      if (!id) return;
      this.savingOptionPrices = true;
      fetch(this._optionPriceUrl(id), {
        method: "PUT",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify({ rows: this._buildOptionPricePayload() })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("save");
        return resp.json();
      }).then(function() {
        self.editingOptionId = null;
        self.optionPriceRows = [];
        showToast("success", gettext("Optieprijzen opgeslagen"));
      }).catch(function() {
        showToast("error", gettext("Optieprijzen opslaan mislukt"));
      }).finally(function() {
        self.savingOptionPrices = false;
      });
    }
  };

  // static/js/products-list/pointer-drag.js
  function createPointerDrag(options) {
    var list = options.list;
    var handleSelector = options.handleSelector;
    var rowSelector = options.rowSelector;
    var keyAttr = options.keyAttr || "data-sort-id";
    var onStart = options.onStart;
    var onMove = options.onMove;
    var onEnd = options.onEnd;
    var clone = null;
    var offsetY = 0;
    var dragKey = null;
    var latestY = 0;
    var rafId = null;
    function rows() {
      return Array.prototype.slice.call(list.querySelectorAll(rowSelector));
    }
    function indexOfKey(all, key) {
      for (var i = 0; i < all.length; i++) {
        if (all[i].getAttribute(keyAttr) === key) return i;
      }
      return -1;
    }
    function stripDirectives(root) {
      var nodes = [root].concat(Array.prototype.slice.call(root.querySelectorAll("*")));
      nodes.forEach(function(node) {
        Array.prototype.slice.call(node.attributes || []).forEach(function(attr) {
          var name = attr.name;
          if (name.charAt(0) === ":" || name.charAt(0) === "@" || name.indexOf("x-") === 0) {
            node.removeAttribute(name);
          }
        });
      });
    }
    function onPointerDown(event) {
      if (event.button != null && event.button !== 0) return;
      if (!event.target || !event.target.closest) return;
      var handle = event.target.closest(handleSelector);
      if (!handle || !list.contains(handle)) return;
      var row = handle.closest(rowSelector);
      if (!row) return;
      if (rows().length < 2) return;
      event.preventDefault();
      dragKey = row.getAttribute(keyAttr);
      var rect = row.getBoundingClientRect();
      offsetY = event.clientY - rect.top;
      clone = row.cloneNode(true);
      stripDirectives(clone);
      clone.classList.add("sort-clone");
      clone.style.width = rect.width + "px";
      clone.style.left = rect.left + "px";
      clone.style.top = rect.top + "px";
      document.body.appendChild(clone);
      latestY = event.clientY;
      if (onStart) onStart(dragKey);
      document.addEventListener("pointermove", onPointerMove);
      document.addEventListener("pointerup", onPointerUp, { once: true });
    }
    function onPointerMove(event) {
      latestY = event.clientY;
      if (clone) clone.style.top = event.clientY - offsetY + "px";
      if (rafId == null) rafId = requestAnimationFrame(processMove);
    }
    function processMove() {
      rafId = null;
      if (!clone) return;
      var all = rows();
      var cur = indexOfKey(all, dragKey);
      if (cur === -1) return;
      var desired = 0;
      for (var i = 0; i < all.length; i++) {
        if (i === cur) continue;
        var box = all[i].getBoundingClientRect();
        if (box.top + box.height / 2 < latestY) desired++;
      }
      if (desired !== cur && onMove) onMove(cur, desired);
    }
    function onPointerUp() {
      document.removeEventListener("pointermove", onPointerMove);
      if (rafId != null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
      if (clone) {
        clone.remove();
        clone = null;
      }
      var key = dragKey;
      dragKey = null;
      if (onEnd) onEnd(key);
    }
    list.addEventListener("pointerdown", onPointerDown);
    return {
      destroy: function() {
        list.removeEventListener("pointerdown", onPointerDown);
        document.removeEventListener("pointermove", onPointerMove);
        if (rafId != null) {
          cancelAnimationFrame(rafId);
          rafId = null;
        }
        if (clone) {
          clone.remove();
          clone = null;
        }
        dragKey = null;
      }
    };
  }

  // static/js/products-form/reorder-drag.js
  var ReorderDragMixin = {
    initVariantDrag: function(listEl) {
      var self = this;
      createPointerDrag({
        list: listEl,
        handleSelector: ".sort-grip",
        rowSelector: ".pf-variant-row",
        keyAttr: "data-sort-id",
        onMove: function(from, to) {
          self.variants.splice(to, 0, self.variants.splice(from, 1)[0]);
        },
        onEnd: function() {
          self._persistRowOrder(self.variants, false);
        }
      });
    },
    initOptionDrag: function(listEl) {
      var self = this;
      createPointerDrag({
        list: listEl,
        handleSelector: ".sort-grip",
        rowSelector: ".pf-option-row",
        keyAttr: "data-sort-id",
        onMove: function(from, to) {
          self.options.splice(to, 0, self.options.splice(from, 1)[0]);
        },
        onEnd: function() {
          self._persistRowOrder(self.options, true);
        }
      });
    },
    /** PATCH display_order voor elke rij in de nieuwe volgorde (optimistisch). */
    _persistRowOrder: function(arr, isOption) {
      var self = this;
      var productId = this.product.id || this.productId;
      if (!productId) return;
      var token = this._csrfToken();
      arr.forEach(function(item, i) {
        if (!item.id) return;
        item.display_order = i;
        var url = isOption ? "/api/products/manage/" + productId + "/options/" + item.id + "/" : "/api/products/manage/" + item.id + "/";
        fetch(url, {
          method: "PATCH",
          headers: { "Content-Type": "application/json", "X-CSRFToken": token },
          credentials: "same-origin",
          body: JSON.stringify({ display_order: i })
        });
      });
    }
  };

  // static/js/products-form/btw.js
  var BtwMixin = {
    // btwRate getter zit in state.js (Object.assign ondersteunt geen getter-mixing)
    calcFromIncl: function(idx) {
      var rate = this.btwRate;
      var incl = parseFloat(String(this.prices[idx].price_incl || "").replace(",", ".")) || 0;
      var excl = rate > 0 ? Math.round(incl / (1 + rate) * 100) / 100 : incl;
      this.prices[idx].price_excl = excl.toFixed(2).replace(".", ",");
    },
    calcFromExcl: function(idx) {
      var rate = this.btwRate;
      var excl = parseFloat(String(this.prices[idx].price_excl || "").replace(",", ".")) || 0;
      this.prices[idx].price_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace(".", ",");
    },
    recalcAllPrices: function() {
      for (var i = 0; i < this.prices.length; i++) {
        if (this.prices[i].price_incl) {
          this.calcFromIncl(i);
        }
      }
    },
    /** Auto-calc option excl from incl input. */
    calcOptionFromIncl: function(idx) {
      var opt = this.options[idx];
      opt.price_adjustment_incl = String(opt.price_adjustment_incl || "").replace(",", ".");
      var rate = this.btwRate;
      var incl = parseFloat(opt.price_adjustment_incl) || 0;
      opt.price_adjustment = rate > 0 ? (Math.round(incl / (1 + rate) * 100) / 100).toFixed(2).replace(".", ",") : incl.toFixed(2).replace(".", ",");
    },
    /** Auto-calc option incl from excl input. */
    calcOptionFromExcl: function(idx) {
      var opt = this.options[idx];
      opt.price_adjustment = String(opt.price_adjustment || "").replace(",", ".");
      var rate = this.btwRate;
      var excl = parseFloat(opt.price_adjustment) || 0;
      opt.price_adjustment_incl = (Math.round(excl * (1 + rate) * 100) / 100).toFixed(2).replace(".", ",");
      opt.price_adjustment = excl.toFixed(2).replace(".", ",");
    }
  };

  // static/js/products-form/changelog.js
  var ChangelogMixin = {
    toggleChangelog: function() {
      this.changelogOpen = !this.changelogOpen;
      if (this.changelogOpen && !this.changelogLoaded) {
        this.loadChangelog();
      }
    },
    loadChangelog: function() {
      var self = this;
      var id = this.productId || this.product.id;
      if (!id) return;
      fetch("/api/products/manage/" + id + "/changelog/", {
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        self.changelog = data.slice(0, 10);
        self.changelogLoaded = true;
      }).catch(function() {
        showToast("error", gettext("Geschiedenis laden mislukt"));
      });
    },
    _timeAgo: function(dateStr) {
      if (!dateStr) return "";
      var now = /* @__PURE__ */ new Date();
      var date = new Date(dateStr);
      var diff = Math.floor((now - date) / 1e3);
      if (diff < 60) return gettext("zojuist");
      if (diff < 3600) {
        var minuten = Math.floor(diff / 60);
        return zin(ngettext("%(aantal)s min geleden", "%(aantal)s min geleden", minuten), { aantal: minuten });
      }
      if (diff < 86400) {
        var uren = Math.floor(diff / 3600);
        return zin(ngettext("%(aantal)s uur geleden", "%(aantal)s uur geleden", uren), { aantal: uren });
      }
      var days = Math.floor(diff / 86400);
      if (days === 1) return gettext("gisteren");
      if (days < 30) return zin(ngettext("%(aantal)s dagen geleden", "%(aantal)s dagen geleden", days), { aantal: days });
      return date.toLocaleDateString(locale, { day: "numeric", month: "short" });
    },
    _changelogText: function(entry) {
      if (entry.action === "created") return gettext("Aangemaakt");
      if (entry.action === "archived") return gettext("Gearchiveerd");
      if (entry.action === "restored") return gettext("Hersteld");
      if (entry.action === "duplicated") return gettext("Gedupliceerd");
      if (entry.action === "updated" && entry.changes) {
        var keys = Object.keys(entry.changes);
        if (keys.length === 0) return gettext("Bijgewerkt");
        var parts = [];
        for (var i = 0; i < keys.length && i < 2; i++) {
          var change = entry.changes[keys[i]];
          if (change && change.old !== void 0 && change.new !== void 0) {
            parts.push(zin(gettext("%(sleutel)s: %(oud)s \u2192 %(nieuw)s"), { sleutel: keys[i], oud: change.old, nieuw: change.new }));
          } else {
            parts.push(zin(gettext("%(sleutel)s gewijzigd"), { sleutel: keys[i] }));
          }
        }
        if (keys.length > 2) parts.push(zin(gettext("+%(aantal)s meer"), { aantal: keys.length - 2 }));
        return parts.join(", ");
      }
      return gettext("Bijgewerkt");
    }
  };

  // static/js/products-form/dialogs.js
  var DialogsMixin = {
    openDuplicateDialog: function() {
      this.duplicateName = zin(gettext("%(naam)s (kopie)"), { naam: this.product.name });
      this.duplicateCopyPrices = true;
      this.duplicateCopyCategories = true;
      this.duplicateCopyRecipe = false;
      this.duplicateZichtbaar = false;
      this.showDuplicateDialog = true;
    },
    closeDuplicateDialog: function() {
      this.showDuplicateDialog = false;
    },
    confirmDuplicate: function() {
      var self = this;
      var id = this.productId || this.product.id;
      fetch("/api/products/manage/" + id + "/duplicate/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": this._csrfToken()
        },
        credentials: "same-origin",
        body: JSON.stringify({
          name: this.duplicateName,
          copy_prices: this.duplicateCopyPrices,
          copy_categories: this.duplicateCopyCategories,
          copy_recipe: this.duplicateCopyRecipe,
          zichtbaar: this.duplicateZichtbaar
        })
      }).then(function(resp) {
        if (!resp.ok) throw new Error("Failed");
        return resp.json();
      }).then(function(data) {
        showToast("success", zin(gettext("\u201C%(naam)s\u201D aangemaakt"), { naam: data.name }));
        window.location.href = "/products/" + data.id + "/bewerken/";
      }).catch(function() {
        showToast("error", gettext("Dupliceren mislukt"));
      });
    },
    // ── Sync dialog ──────────────────────────────────────
    /**
     * Variant op een basisdeeg: het stuksgewicht van de variant (basisdeeg + extra's) als
     * voorstel voor het productgewicht (besluit productowner 7 dec 2026). Alleen aangevinkt als het
     * product nog geen gewicht heeft: een getypt productgewicht blijft staan tot de bakker kiest.
     */
    gewichtVoorstelTonen: function() {
      return !!this.syncData.voorstel_gewicht && !this.product.volgt_recept;
    },
    gewichtVoorstelAan: function() {
      return this.gewichtVoorstelTonen() && !this.product.weight_grams;
    },
    confirmSync: function() {
      if (this.syncGewicht && this.gewichtVoorstelTonen()) {
        this.product.weight_grams = this.syncData.voorstel_gewicht;
      }
      if (this.syncIngredients && this.syncData.ingredients_text) {
        this.product.ingredients_text = this.syncData.ingredients_text;
      }
      if (this.syncAllergens && this.syncData.allergens.length > 0) {
        this.product.allergens = this.syncData.allergens.slice();
      }
      if (this.syncNutrition && this.syncData.nutrition_per_100g && this.syncData.nutrition_per_100g.is_complete === true) {
        var n = this.syncData.nutrition_per_100g;
        this.product.energy_kj = n.energy_kj;
        this.product.fat = n.fat;
        this.product.saturated_fat = n.saturated_fat;
        this.product.carbohydrates = n.carbohydrates;
        this.product.sugars = n.sugars;
        this.product.protein = n.protein;
        this.product.salt = n.salt;
      }
      this.product.recipe_synced_at = (/* @__PURE__ */ new Date()).toISOString();
      this.isRecipeStale = false;
      this.checkAllergenHints();
      this.showSyncDialog = false;
      if (this.syncRecipeId) {
        var token = document.querySelector("[name=csrfmiddlewaretoken]");
        var csrfValue = token ? token.value : "";
        fetch("/api/alerts/mark-related-read/", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json", "X-CSRFToken": csrfValue },
          body: JSON.stringify({ related_object_type: "recipe", related_object_id: this.syncRecipeId })
        });
      }
    },
    cancelSync: function() {
      this.showSyncDialog = false;
    },
    openResyncDialog: function() {
      var self = this;
      if (!this.product.recipe) return;
      fetch("/recipes/api/recipes/?id=" + encodeURIComponent(this.product.recipe), {
        credentials: "same-origin"
      }).then(function(resp) {
        return resp.json();
      }).then(function(data) {
        var match = null;
        for (var i = 0; i < data.length; i++) {
          if (data[i].id === self.product.recipe) {
            match = data[i];
            break;
          }
        }
        if (!match) {
          showToast("error", gettext("Recept niet gevonden"));
          return;
        }
        self.syncRecipeId = match.id;
        self.syncData = {
          recipe_name: match.name,
          ingredients_text: match.ingredients_text || "",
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
        fetch("/recipes/api/calculate/" + match.id + "/", { credentials: "same-origin" }).then(function(resp) {
          return resp.ok ? resp.json() : null;
        }).then(function(calcData) {
          if (calcData && calcData.nutrition_per_100g) {
            self.syncData.nutrition_per_100g = calcData.nutrition_per_100g;
            self.syncNutrition = calcData.nutrition_per_100g.is_complete === true;
          }
        }).catch(function() {
        });
        self.showSyncDialog = true;
      }).catch(function() {
        showToast("error", gettext("Receptgegevens ophalen mislukt"));
      });
    },
    // ── Archive ────────────────────────────────────────────
    confirmArchive: function() {
      var self = this;
      var id = this.productId || this.product.id;
      showConfirm({
        title: gettext("Archiveren"),
        desc: zin(gettext("Weet je zeker dat je \u201C%(naam)s\u201D wilt archiveren?"), { naam: this.product.name }),
        confirmText: gettext("Archiveren"),
        danger: true,
        onConfirm: function() {
          fetch("/api/products/manage/" + id + "/archive/", {
            method: "POST",
            headers: { "X-CSRFToken": self._csrfToken() },
            credentials: "same-origin"
          }).then(function(resp) {
            if (resp.ok) {
              showToast("success", gettext("Product gearchiveerd"));
              window.location.href = "/products/";
            }
          }).catch(function() {
            showToast("error", gettext("Archiveren mislukt"));
          });
        }
      });
    }
  };

  // static/js/products-form/helpers.js
  var HelpersMixin = {
    _formatDecimal: function(val) {
      if (!val) return "0,00";
      return parseFloat(val).toFixed(2).replace(".", ",");
    },
    _csrfToken: function() {
      var el = document.querySelector("[name=csrfmiddlewaretoken]");
      if (el) return el.value;
      var match = document.cookie.match(/csrftoken=([^;]+)/);
      return match ? match[1] : "";
    },
    // is_new_until = vandaag + 30 dagen als 'YYYY-MM-DD'. Enige bron voor de
    // +30-berekening (gebruikt door save() en de newUntilLabel-hint).
    _computeNewUntilIso: function() {
      var d = /* @__PURE__ */ new Date();
      d.setDate(d.getDate() + 30);
      return d.toISOString().slice(0, 10);
    },
    // 'YYYY-MM-DD' -> NL-datum, bv. "7 juli 2026". Datum uit componenten
    // gebouwd zodat een tijdzone-offset de dag niet verschuift.
    _formatDutchDate: function(iso) {
      if (!iso) return "";
      var parts = iso.split("-");
      var d = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
      return datumLang(d);
    },
    // Voorraad-cijfers overnemen uit een server-respons. Altijd server-truth:
    // de stand wordt nooit client-side bijgewerkt, want de claims (ook die van
    // andere kanalen) kent alleen de server.
    _setVoorraad: function(data) {
      if (data.voorraad_totaal == null) {
        this.voorraadTotaal = null;
        this.voorraadBeschikbaar = null;
        return;
      }
      this.voorraadTotaal = data.voorraad_totaal;
      this.voorraadBeschikbaar = data.voorraad_beschikbaar;
      this.voorraadStand = data.voorraad_totaal;
    }
  };

  // static/js/products-form/index.js
  document.addEventListener("alpine:init", function() {
    Alpine.data("productForm", function() {
      var state = initialProductFormState();
      return Object.assign(
        state,
        InitMixin,
        SaveMixin,
        ImageMixin,
        RecipeMixin,
        AllergensMixin,
        FieldsMixin,
        VariantsMixin,
        VariantPricesMixin,
        OptionsMixin,
        ReorderDragMixin,
        BtwMixin,
        ChangelogMixin,
        DialogsMixin,
        HelpersMixin
      );
    });
  });
})();
