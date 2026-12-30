/**
 * Product Picker — gedeelde Alpine factory (R5b).
 *
 * Wordt gemount in `templates/orders/_product_picker.html`. Pre-fetcht
 * producten via `/orders/api/picker-products/` en levert tile/list/expand
 * UI met variants/options/qty. Bij Toevoegen-klik dispatcht het component
 * een DOM-event `product-picker:add` met payload:
 *   { productId, qty, variantId, optionIds }
 *
 * De ouder-scope (bv. orderDetail of order-create) luistert via
 * `@product-picker:add="addLine($event.detail)"` (Alpine) en doet de
 * server-call zelf — de picker zelf weet niets van order-API's.
 *
 * Geen direct UI-state ownership over modal-open/sluit: dat doet de
 * ouder. De picker is herbruikbaar in modal of in-page.
 *
 * Mount-voorbeeld:
 *   <div x-data="productPicker({ orderId: 42, priceCategory: 'retail' })"
 *        @product-picker:add="addLine($event.detail)">
 *     {% include "orders/_product_picker.html" %}
 *   </div>
 *
 * Browser-baseline: Safari 14 (geen `at()`, geen `??=`, geen private fields).
 */

/**
 * Fuzzy match — letters van `query` moeten in volgorde voorkomen in `text`
 * (case-insensitive). Bijv. 'cro' matcht 'Croissant', 'bv' matcht
 * 'Broodje vol'. Geeft instant feedback tijdens typen zonder API-call.
 */
function _productPickerFuzzyMatch(text, query) {
  if (!query) return true;
  text = String(text || '').toLowerCase();
  query = String(query).toLowerCase();
  var t = 0;
  for (var q = 0; q < query.length; q++) {
    var ch = query[q];
    while (t < text.length && text[t] !== ch) t++;
    if (t >= text.length) return false;
    t++;
  }
  return true;
}

/** Kleine letters zonder accenten: 'Céréales' vindt je ook met 'cereales'. */
function _productPickerPlat(text) {
  var s = String(text || '').toLowerCase();
  return s.normalize ? s.normalize('NFD').replace(/[\u0300-\u036f]/g, '') : s;
}

window.productPicker = function (options) {
  options = options || {};
  // Letterlijke gettext-aanroepen voor de extractie; zonder catalogus blijft het Nederlands.
  var gettext = window.django && typeof django.gettext === 'function'
    ? django.gettext
    : function (s) { return s; };
  var pgettext = window.django && typeof django.pgettext === 'function'
    ? django.pgettext
    : function (c, s) { return s; };
  return {
    // ── Config (caller-supplied) ─────────────────────────────────
    apiUrl: options.apiUrl || '/orders/api/picker-products/',
    orderId: options.orderId || null,
    pageSize: options.pageSize || 50,
    // Kassa (PLAN_KASSA_ZOALS_DE_DEMO, de productowner 29 nov): altijd tegels, ook boven de 20 producten;
    // alleen tijdens het zoeken een lijst.
    altijdTegels: !!options.altijdTegels,
    // priceCategory: ofwel een statische slug (string) ofwel een function
    // die het slug returnt (reactief, voor callers waar de category
    // verandert na klant-wissel, bv. order-create).
    _priceCategoryFn: typeof options.priceCategoryFn === 'function'
      ? options.priceCategoryFn
      : function () { return options.priceCategory || 'retail'; },
    get activePriceCategory() {
      return this._priceCategoryFn() || 'retail';
    },
    // lineQuantityFn: optionele caller-functie die het huidige aantal
    // van productId in de cart/order returnt. Wordt door de badge
    // gebruikt om "3×" rechtsboven in de tile te tonen.
    _lineQuantityFn: typeof options.lineQuantityFn === 'function'
      ? options.lineQuantityFn
      : null,
    // collapsibleCategories: touch-modus (kassa). De categorie-balk wordt dan
    // een knop die de categorieen INLINE eronder openklapt (i.p.v. de
    // horizontaal scrollende balk). Default uit -> backoffice/desktop ongewijzigd.
    collapsibleCategories: !!options.collapsibleCategories,
    // allowFreeLine: false verbergt "Losse verkoop" (vrij bedrag zonder product).
    // Een vaste bestelling kent alleen echte producten (wijzig-modal herhalingen).
    allowFreeLine: options.allowFreeLine !== false,
    // quickCategorySlugs: de meest-verkochte categorie-slugs (server, A4) die als
    // directe knoppen bovenaan komen. Leeg (backoffice) -> geen quick-rij.
    quickCategorySlugs: Array.isArray(options.quickCategorySlugs) ? options.quickCategorySlugs : [],
    // startOnFirstCategory: open op de eerste categorie i.p.v. "Alles" (kassa).
    // Eerste = de eerste quick-knop, anders de eerste uit de volledige lijst.
    // Default uit -> backoffice ongewijzigd.
    startOnFirstCategory: !!options.startOnFirstCategory,
    // Kassa: gedeelde bron (static/js/kassa/productbron.js), één fetch voor alle kiezers.
    productbron: options.productbron || null,
    // Kassa-plafond voor een vrij bedrag (anti-vingerfout). 0 = geen plafond
    // (backoffice); de kassa-mounts geven dit mee (COMMIT_5). De server is de
    // echte gate; dit is alleen de client-spiegel.
    // Plafond: expliciete optie, anders het kassa-ambient `data-free-amount-cap`
    // (backoffice heeft die attr niet -> 0 = geen client-plafond; server blijft de gate).
    freeAmountCap: parseFloat(options.freeAmountCap || document.body.getAttribute('data-free-amount-cap') || 0) || 0,
    // Toont het bedrag incl. of excl. btw in de modal. Reactief (verandert mee
    // met de klant/prijscategorie in order-aanmaak); default incl (kassa = B2C).
    _inclVatFn: typeof options.inclVatFn === 'function' ? options.inclVatFn : function () { return true; },

    // ── State ────────────────────────────────────────────────────
    products: [],
    productSearch: '',
    productPage: 1,
    productTotalPages: 1,
    productHasMore: false,
    // Gezochte producten zonder prijs in deze prijscategorie (namen; klikproef 11 dec 2026, punt 5).
    zonderPrijs: [],
    productLoading: false,

    // Categorie-filter (client-side filtering op `activeCategory` slug)
    categories: [],
    activeCategory: 'all',
    categoriesOpen: false, // touch-modus: is de categorie-accordion uitgeklapt?

    // Vrije verkoop ("Diversen"-tegel): config uit /orders/api/free-line-config/
    // (presets + BTW-categorieen). De modal die de tegel opent komt in een
    // volgende commit; hier alleen de tegel + de "Diversen"-tab.
    _freeLineConfig: { presets: [], vat_categories: [], loaded: false },
    freeModalOpen: false,
    // Modal-invoer (vrije regel): bedrag PER STUK + aantal + tarief-bron + omschrijving.
    freeAmountStr: '',
    freeQty: 1,
    freePresetId: null,
    freeVatCategoryId: null,
    freeDescription: '',
    freeBtwChoice: null,

    // Expand-flow state (per-product)
    expandedProduct: null,
    selectedVariant: null,
    selectedOptions: [],
    qty: 1,
    // Persoonlijke tekst (tekst-op-product) voor het uitgeklapte product.
    // Hard afgekapt op `custom_text_max_chars` via maxlength in de template;
    // leeg/whitespace telt als niet ingevuld (geen fee, niet meegestuurd).
    customText: '',

    // ═══════════════════════════════════════════════════════
    // GETTERS
    // ═══════════════════════════════════════════════════════

    /** Toon tegels bij ≤20 zichtbare producten en geen zoekopdracht; anders lijst. */
    get useTileView() {
      if (this.productSearch && this.productSearch.trim()) return false;
      if (this.altijdTegels) return true;
      return this.filteredProducts.length <= 20;
    },

    /** Filter op `activeCategory` plus directe fuzzy-match op naam+SKU (`productSearch`). */
    get filteredProducts() {
      var self = this;
      var query = (this.productSearch || '').trim();
      // Zoeken gaat door alles, niet alleen de open categorie (productowner 30 nov: "jam" vond niets
      // omdat de kassa op Brood stond). Wie het woord letterlijk in de naam heeft, staat bovenaan.
      if (query) {
        var woord = _productPickerPlat(query);
        var letterlijk = [];
        var los = [];
        this.products.forEach(function (p) {
          var tekst = p.name + ' ' + (p.sku || '');
          if (_productPickerPlat(tekst).indexOf(woord) !== -1) letterlijk.push(p);
          else if (_productPickerFuzzyMatch(_productPickerPlat(tekst), woord)) los.push(p);
        });
        return letterlijk.concat(los);
      }
      return this.products.filter(function (p) {
        if (self.activeCategory && self.activeCategory !== 'all') {
          if (!p.categories || p.categories.indexOf(self.activeCategory) === -1) {
            return false;
          }
        }
        return true;
      });
    },

    // ═══════════════════════════════════════════════════════
    // LIFECYCLE
    // ═══════════════════════════════════════════════════════

    init: function () {
      var self = this;
      // Kassa: eerst de startcategorie, anders bouwt de kiezer eerst "Alles" (handheld COMMIT_4).
      this._startKlaar = this.loadCategories();
      this.loadProducts('', 1);
      if (this.allowFreeLine) this.loadFreeLineConfig();
      // Kassa (COMMIT_9): de bron toonde de bewaarde lijst; een andere verse lijst komt hier binnen.
      if (this.productbron && this.productbron.opVers) this.productbron.opVers(function (url, data) {
        if (url.indexOf('picker-categories') !== -1 && Array.isArray(data)) self.categories = data;
        else if (url === self._bronUrl && !self.productSearch) self.products = data.products || [];
      });

      // Herlaad de lijst zodra de klant-prijscategorie wijzigt (kassa: andere klant of klant
      // gewist). $watch vuurt niet bij init; in de order-detail modal vuurt hij nooit.
      this.$watch('activePriceCategory', function () {
        self.loadProducts(self.productSearch, 1, true);
      });
    },

    /** JSON van de server; zonder zoekterm via de gedeelde productbron als die er is. */
    _haalJson: function (url, viaBron, vers) {
      if (this.productbron && viaBron) return this.productbron.haal(url, vers);
      return fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' }, credentials: 'same-origin' })
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        });
    },

    loadCategories: function () {
      var self = this;
      return this._haalJson('/orders/api/picker-categories/', true)
        .then(function (data) {
          self.categories = Array.isArray(data) ? data : [];
          self._applyStartCategory();
        })
        .catch(function () {
          self.categories = [];
        });
    },

    /**
     * Config voor de "Diversen"-tegel (vrije verkoop). Eén bron voor alle
     * picker-schermen; faalt de fetch, dan blijft de tegel weg (fail-safe).
     */
    loadFreeLineConfig: function () {
      var self = this;
      this._haalJson('/orders/api/free-line-config/', true)
        .then(function (data) {
          self._freeLineConfig = {
            presets: data.presets || [],
            vat_categories: data.vat_categories || [],
            loaded: true
          };
        })
        .catch(function () {
          self._freeLineConfig = { presets: [], vat_categories: [], loaded: false };
        });
    },

    /** Is de Diversen-ingang beschikbaar? (config geladen + minstens 1 BTW-tarief). */
    get _diversenAvailable() {
      return this._freeLineConfig.loaded && this._freeLineConfig.vat_categories.length > 0;
    },

    /** Categorieen + de synthetische "Diversen"-tab (computed -> geen fetch-race).
     *  Sleutel `__diversen__` (niet `diversen`): een echte categorie met slug
     *  `diversen` zou anders een dubbele x-for-key geven -> Alpine breekt. */
    get displayCategories() {
      if (!this._diversenAvailable) return this.categories;
      return this.categories.concat([{ slug: '__diversen__', name: gettext('Losse verkoop') }]);
    },

    /** Quick-categorieen (A4): de meest-verkochte slugs (server) omgezet naar
     *  {slug,name} in serverorde, alleen die echt bestaan. Leeg -> de rij is
     *  verborgen (backoffice geeft geen slugs mee). */
    get quickCategories() {
      if (!this.quickCategorySlugs.length || !this.categories.length) return [];
      var bySlug = {};
      this.categories.forEach(function (c) { bySlug[c.slug] = c; });
      return this.quickCategorySlugs
        .map(function (slug) { return bySlug[slug]; })
        .filter(function (c) { return !!c; });
    },

    /** Actieve categorie staat NIET in de quick-rij (en is niet "Alles"): dan
     *  draagt de "Meer"-knop haar naam, zodat je ziet waar je zit. */
    get activeOutsideQuick() {
      if (this.activeCategory === 'all') return false;
      var active = this.activeCategory;
      return !this.quickCategories.some(function (c) { return c.slug === active; });
    },

    /** Toon de Diversen-tegel in het grid: in "Alles"/"Diversen", geen zoekopdracht. */
    get showDiversenTile() {
      if (this.productSearch && this.productSearch.trim()) return false;
      if (!this._diversenAvailable) return false;
      return this.activeCategory === 'all' || this.activeCategory === '__diversen__';
    },

    /** Klik op de Diversen-tegel: reset de invoer + open de modal. */
    diversenTileClick: function () {
      this._resetFreeInputs();
      this.freeModalOpen = true;
    },

    /** Sluit de modal + reset de invoer. */
    closeFreeModal: function () {
      this.freeModalOpen = false;
      this._resetFreeInputs();
    },

    get freePresets() { return this._freeLineConfig.presets || []; },
    get freeVatCategories() { return this._freeLineConfig.vat_categories || []; },

    /** Ingetikt bedrag als getal ("2,50" en "2.50" -> 2.5). */
    get freeAmountValue() {
      var n = parseFloat((this.freeAmountStr || '').replace(',', '.'));
      return isNaN(n) ? 0 : n;
    },
    get freeRateSelected() {
      return this.freePresetId !== null || this.freeVatCategoryId !== null;
    },
    /** Toont het bedrag incl. of excl. btw (volgt de prijscategorie van de order). */
    get freeInclVat() {
      return !!this._inclVatFn();
    },
    /** Client-spiegel van het kassa-plafond (0 = geen plafond, bv. backoffice). */
    get freeOverMax() {
      return this.freeAmountCap > 0 && this.freeAmountValue > this.freeAmountCap;
    },
    /** Toevoegen pas bij bedrag > 0, binnen plafond, en een gekozen tarief. */
    get freeCanAdd() {
      return this.freeAmountValue > 0 && !this.freeOverMax && this.freeRateSelected;
    },
    /** Regeltotaal = bedrag per stuk x aantal (voor de modal-weergave). */
    get freeLineTotal() {
      return this.freeAmountValue * this.freeQty;
    },
    /** Het regeltotaal als tekst voor de modal; de kassa (zonder de hulp) houdt zijn notatie. */
    get freeLineTotalText() {
      var totaal = this.freeLineTotal.toFixed(2);
      return window.BoBedrag ? '= ' + window.BoBedrag.bedrag(totaal) : '= € ' + totaal;
    },

    freeIncQty: function () { this.freeQty += 1; },
    freeDecQty: function () { if (this.freeQty > 1) this.freeQty -= 1; },

    /** Numpad-toets: '0'..'9' | ',' | 'back'. Max 2 decimalen, één komma. */
    freeNumKey: function (key) {
      if (key === 'back') { this.freeAmountStr = this.freeAmountStr.slice(0, -1); return; }
      if (key === ',') {
        if (this.freeAmountStr.indexOf(',') !== -1) return;
        this.freeAmountStr = (this.freeAmountStr || '0') + ',';
        return;
      }
      var parts = this.freeAmountStr.split(',');
      if (parts.length === 2 && parts[1].length >= 2) return; // al 2 decimalen
      this.freeAmountStr += key;
    },

    /** Drie vaste BTW-knoppen (Hoog/Laag/Geen, hoog eerst); niveau-woord uit het tarief. */
    get freeBtwButtons() {
      var self = this;
      return this.freeVatCategories
        .slice()
        .sort(function (a, b) { return parseFloat(b.rate) - parseFloat(a.rate); })
        .map(function (v) {
          return { id: v.id, level: self._btwLevel(parseFloat(v.rate) || 0) };
        });
    },
    _btwLevel: function (rate) {
      if (rate <= 0) return pgettext('btw-niveau', 'Geen');
      if (rate < 0.15) return pgettext('btw-niveau', 'Laag');
      return pgettext('btw-niveau', 'Hoog');
    },
    /**
     * Kies een BTW-niveau. Standaard de BTW-categorie zelf (= standaard omzet-
     * grootboek); is er voor ditzelfde tarief een preset met een eigen grootboek
     * ingesteld, dan pakt 'ie die ("standaard, tenzij anders ingesteld").
     */
    selectFreeBtw: function (vatCatId) {
      this.freeBtwChoice = vatCatId;
      var i, rate = null;
      for (i = 0; i < this.freeVatCategories.length; i++) {
        if (this.freeVatCategories[i].id === vatCatId) {
          rate = parseFloat(this.freeVatCategories[i].rate);
          break;
        }
      }
      var preset = null;
      for (i = 0; i < this.freePresets.length; i++) {
        if (parseFloat(this.freePresets[i].rate) === rate) { preset = this.freePresets[i]; break; }
      }
      if (preset) {
        this.freePresetId = preset.id;
        this.freeVatCategoryId = null;
      } else {
        this.freePresetId = null;
        this.freeVatCategoryId = vatCatId;
      }
    },

    /**
     * Voeg de vrije regel toe: dispatch `product-picker:add` met een vrije-payload
     * (`isFree`). De consumer-handlers (kassa-cart / order-create / order-detail)
     * herkennen die in COMMIT_5-7; de picker zelf weet niets van het mandje.
     */
    addFreeLine: function () {
      if (!this.freeCanAdd) return;
      this.$dispatch('product-picker:add', {
        isFree: true,
        freeAmount: this.freeAmountValue,
        qty: this.freeQty,
        presetId: this.freePresetId,
        vatCategoryId: this.freeVatCategoryId,
        rate: this._freeSelectedRate(),
        description: (this.freeDescription || '').trim(),
        productName: this._freeLabel()
      });
      this.closeFreeModal();
    },

    /** BTW-tarief van de gekozen knop (voor de excl-btw mandje-weergave bij de consumer). */
    _freeSelectedRate: function () {
      var i;
      if (this.freePresetId !== null) {
        for (i = 0; i < this.freePresets.length; i++) {
          if (this.freePresets[i].id === this.freePresetId) return parseFloat(this.freePresets[i].rate) || 0;
        }
      }
      if (this.freeVatCategoryId !== null) {
        for (i = 0; i < this.freeVatCategories.length; i++) {
          if (this.freeVatCategories[i].id === this.freeVatCategoryId) return parseFloat(this.freeVatCategories[i].rate) || 0;
        }
      }
      return 0;
    },
    /** Mandje-label: de getypte omschrijving, anders gewoon "Losse verkoop". */
    _freeLabel: function () {
      var d = (this.freeDescription || '').trim();
      return d || gettext('Losse verkoop');
    },
    _resetFreeInputs: function () {
      this.freeAmountStr = '';
      this.freeQty = 1;
      this.freePresetId = null;
      this.freeVatCategoryId = null;
      this.freeDescription = '';
      this.freeBtwChoice = null;
    },

    /** Naam van de actieve categorie voor het label op de accordion-knop. */
    get activeCategoryName() {
      if (this.activeCategory === 'all') return gettext('Alles');
      for (var i = 0; i < this.displayCategories.length; i++) {
        if (this.displayCategories[i].slug === this.activeCategory) return this.displayCategories[i].name;
      }
      return gettext('Alles');
    },

    /** Touch-modus: klap de categorie-accordion open/dicht. */
    toggleCategories: function () {
      this.categoriesOpen = !this.categoriesOpen;
    },

    /** Kassa: na het laden van de categorieen naar de eerste categorie, maar
     *  alleen als de medewerker zelf nog niets koos (fetch-race). */
    _applyStartCategory: function () {
      if (!this.startOnFirstCategory || this.activeCategory !== 'all') return;
      var first = this.quickCategories[0] || this.categories[0];
      if (first) this.activeCategory = first.slug;
    },

    selectCategory: function (slug) {
      this.activeCategory = slug;
      this.expandedProduct = null;
      // Touch-modus: na een keuze de accordion weer dichtklappen zodat de
      // producten meteen in beeld komen.
      if (this.collapsibleCategories) this.categoriesOpen = false;
    },

    // ═══════════════════════════════════════════════════════
    // SERVER FETCH
    // ═══════════════════════════════════════════════════════

    loadProducts: function (search, page, vers) {
      var self = this;
      search = search || '';
      page = page || 1;
      this.productLoading = true;

      var url = this.apiUrl + '?search=' + encodeURIComponent(search) + '&page=' + page + '&page_size=' + this.pageSize;
      // Met orderId (order-detail modal) dat pad; anders de klant-prijscategorie (slug > order_id).
      if (this.orderId) {
        url += '&order_id=' + this.orderId;
      } else {
        url += '&price_category=' + encodeURIComponent(this.activePriceCategory);
      }

      if (!search) this._bronUrl = url;
      this._haalJson(url, !search, vers)
        .then(function (data) {
          return self.startOnFirstCategory ? self._startKlaar.then(function () { return data; }) : data;
        })
        .then(function (data) {
          self.products = data.products || [];
          self.productPage = data.page || 1;
          self.productTotalPages = data.total_pages || 1;
          self.productHasMore = !!data.has_more;
          self.zonderPrijs = data.zonder_prijs || [];
        })
        .catch(function () {
          self.products = [];
          self.productPage = 1;
          self.productTotalPages = 1;
          self.productHasMore = false;
          self.zonderPrijs = [];
        })
        .finally(function () {
          self.productLoading = false;
          self.expandedProduct = null;
        });
    },

    // ═══════════════════════════════════════════════════════
    // EXPAND-FLOW
    // ═══════════════════════════════════════════════════════

    /**
     * Tile-klik: direct toevoegen als geen varianten/opties, anders expand.
     */
    tileClick: function (product) {
      if (product._unavailable) return;
      // Kassa: het keuzeblad (ADR-0025) handelt producten met keuzelijsten af.
      if (window.keuzebladStart && window.keuzebladStart(product, this)) return;
      var hasVariants = product.variants && product.variants.length > 0;
      var hasOptions = product.options && product.options.length > 0;
      // Ook expanden bij een tekst-op-product zonder varianten/opties: anders
      // zou de balie het persoonlijke-tekstveld nooit te zien krijgen.
      if (hasVariants || hasOptions || product.allows_custom_text) {
        this.toggleExpand(product.id);
      } else {
        this.quickAdd(product);
      }
    },

    toggleExpand: function (productId) {
      if (this.expandedProduct === productId) {
        this.expandedProduct = null;
        return;
      }
      this.expandedProduct = productId;
      this.selectedOptions = [];
      this.qty = 1;
      this.customText = '';
      var product = this._findProduct(productId);
      if (product && product.variants && product.variants.length > 0) {
        this.selectedVariant = product.variants[0].id;
      } else {
        this.selectedVariant = null;
      }
    },

    toggleOption: function (optionId) {
      var idx = this.selectedOptions.indexOf(optionId);
      if (idx === -1) {
        this.selectedOptions.push(optionId);
      } else {
        this.selectedOptions.splice(idx, 1);
      }
    },

    // ═══════════════════════════════════════════════════════
    // ADD-FLOW (dispatchen events naar caller)
    // ═══════════════════════════════════════════════════════

    quickAdd: function (product) {
      if (product._unavailable) return;
      // Auto-select eerste variant bij quick-add (gedrag uit order-create
      // POS-flow: een product met varianten kan niet "zonder variant"
      // toegevoegd worden; pak de eerste).
      var variantId = null;
      if (product.variants && product.variants.length > 0) {
        variantId = product.variants[0].id;
      }
      this._dispatchAdd({
        productId: product.id,
        qty: 1,
        variantId: variantId,
        optionIds: []
      });
    },

    addFromExpanded: function (product) {
      if (product._unavailable) return;
      this._dispatchAdd({
        productId: product.id,
        qty: this.qty,
        variantId: this.selectedVariant,
        optionIds: this.selectedOptions.slice(),
        customText: this.customText
      });
      // Reset expanded-state zodat de bakker volgende product kan toevoegen.
      this.expandedProduct = null;
      this.qty = 1;
      this.selectedVariant = null;
      this.selectedOptions = [];
      this.customText = '';
    },

    /**
     * Dispatch `product-picker:add` event met een verrijkte payload:
     *   { productId, qty, variantId, optionIds, product, variant, options,
     *     unitPrice, customText, imageUrl }
     *
     * Caller-handlers kiezen zelf wat ze gebruiken:
     *  - Order-detail "+ Product"-modal: alleen productId + qty (server-add).
     *  - Order-create POS-flow: gebruikt ook product/variant/options/unitPrice
     *    om de orderLine met namen en prijzen lokaal te bouwen.
     *
     * `customText` is de getrimde persoonlijke tekst (leeg = niet ingevuld);
     * de fee-incl wordt in `unitPrice` meegeteld zodat de mandje-som klopt
     * (server hersnapshot de fee, dit is alleen de weergave). `imageUrl` is
     * de variant-foto met terugval op het hoofdproduct.
     */
    _dispatchAdd: function (payload) {
      var product = this._findProduct(payload.productId);
      var variant = null;
      var options = [];
      var unitPrice = 0;
      var customText = '';
      var imageUrl = null;
      if (product) {
        if (payload.variantId && product.variants) {
          for (var i = 0; i < product.variants.length; i++) {
            if (product.variants[i].id === payload.variantId) {
              variant = product.variants[i];
              break;
            }
          }
        }
        if (payload.optionIds && payload.optionIds.length > 0 && product.options) {
          for (var j = 0; j < product.options.length; j++) {
            if (payload.optionIds.indexOf(product.options[j].id) !== -1) {
              options.push(product.options[j]);
            }
          }
        }
        unitPrice = this._calculateUnitPrice(product, variant, options) + (payload.meerprijsIncl || 0);
        // Persoonlijke tekst: alleen niet-lege tekst telt mee; pas dan de fee.
        var trimmed = (payload.customText || '').trim();
        if (product.allows_custom_text && trimmed.length > 0) {
          customText = trimmed;
          unitPrice += parseFloat(product.custom_text_fee_incl) || 0;
        }
        imageUrl = (variant && variant.image_url) || product.image_url || null;
      }
      this.$dispatch('product-picker:add', {
        productId: payload.productId,
        qty: payload.qty,
        variantId: payload.variantId,
        optionIds: payload.optionIds || [],
        product: product,
        variant: variant,
        options: options,
        unitPrice: unitPrice,
        customText: customText,
        imageUrl: imageUrl,
        keuzes: payload.keuzes || [],
        keuzeNamen: payload.keuzeNamen || [],
        meerprijsIncl: payload.meerprijsIncl || 0
      });
    },

    _calculateUnitPrice: function (product, variant, options) {
      var basePrice = 0;
      var slug = this.activePriceCategory;
      var src = variant || product;
      if (src && src.prices && src.prices[slug]) {
        basePrice = parseFloat(src.prices[slug].incl) || 0;
      }
      var adjustment = 0;
      for (var i = 0; i < options.length; i++) {
        adjustment += parseFloat(options[i].price_adjustment_incl) || 0;
      }
      return basePrice + adjustment;
    },

    // ═══════════════════════════════════════════════════════
    // HELPERS
    // ═══════════════════════════════════════════════════════

    /**
     * Alleen weergave. In de backoffice dezelfde notatie als het filter `bedrag` (NL-23a); de
     * kassa laadt die hulp niet en houdt zijn eigen notatie.
     */
    formatPrice: function (amount) {
      if (window.BoBedrag) return window.BoBedrag.bedrag(amount);
      return '€' + amount.toFixed(2).replace('.', ',');
    },

    /**
     * Foto voor het uitgeklapte product: de gekozen variant z'n eigen foto
     * (die uit C1 al de parent-fallback bevat), anders de hoofdproduct-foto.
     * Voedt de variant-thumbnail in het detailpaneel.
     */
    variantImageFor: function (product) {
      if (product && product.variants && product.variants.length > 0 && this.selectedVariant) {
        for (var i = 0; i < product.variants.length; i++) {
          if (product.variants[i].id === this.selectedVariant && product.variants[i].image_url) {
            return product.variants[i].image_url;
          }
        }
      }
      return (product && product.image_url) || null;
    },

    /** Aantal van productId in caller's cart/order (of 0 als geen fn). */
    getQtyInLines: function (productId) {
      if (!this._lineQuantityFn) return 0;
      return this._lineQuantityFn(productId) || 0;
    },

    /**
     * Tekst van het voorraad-signaal, of '' als dit artikel geen voorraad
     * bijhoudt. Zacht signaal: de balie mag doorverkopen, ook onder nul, dus
     * "op" is een mededeling en geen blokkade.
     */
    voorraadChipText: function (product) {
      if (product.voorraad === null || product.voorraad === undefined) return '';
      if (product.voorraad <= 0) return 'op';
      return 'nog ' + product.voorraad;
    },

    voorraadChipClass: function (product) {
      if (product.voorraad === null || product.voorraad === undefined) return '';
      if (product.voorraad <= 0) return 'is-out';
      if (product.voorraad <= (product.low_stock_threshold || 3)) return 'is-low';
      return '';
    },

    _findProduct: function (productId) {
      for (var i = 0; i < this.products.length; i++) {
        if (this.products[i].id === productId) return this.products[i];
      }
      return null;
    }
  };
};
