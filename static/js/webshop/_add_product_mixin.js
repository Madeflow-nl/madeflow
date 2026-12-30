/**
 * Shared Alpine-mixin voor de "Voeg toe uit assortiment"-modal.
 *
 * Hergebruikt door:
 * - orderEdit() (losse orders, /account/bestellingen/<id>/wijzig/)
 * - recurringEdit() (mijn herhalingen, /account/mijn-herhalingen/)
 *
 * Spread in je outer Alpine factory via Object.assign(addProductMixin(), {...}).
 * De mixin verwacht een `this.lines` array op de outer scope met items in de
 * vorm `{product_id, name, quantity, unit_price_eur, image_url}`.
 *
 * Companion partial: templates/webshop/_add_product_modal.html
 * Companion CSS:     scroll-chevron + oe-* classes in static/webshop/css/style.css
 *                    + page-scoped modal styles in de consumer-template.
 *
 * Safari 14 baseline: geen optional chaining, geen Array.at(), geen
 * crypto.randomUUID() of structuredClone().
 */

window.addProductMixin = function () {
  return {
    // State
    catalog: [],
    catalogLoaded: false,
    categories: [],
    selectedCategory: null,
    addSearch: '',
    showAddModal: false,
    // Hoe de bestelling geleverd wordt waar deze kiezer bij hoort: 'ophalen' (alles,
    // ook vers brood) of 'post' (geen vers brood). Gaat mee naar de catalogus, zodat
    // de kiezer niet de deur volgt die de klant eerder in de winkel koos.
    catalogDeur: 'ophalen',
    catalogBestelling: null,

    // Weergave: bedrag als "€ 5,00" (NL-komma, ADR-0010), zelfde vorm als de kaart
    // in Mijn herhalingen. Leeg of ongeldig telt als 0.
    euro: function (bedrag) {
      var num = parseFloat(bedrag);
      var vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(isNaN(num) ? 0 : num));
      if (vreemd) return vreemd;
      return '€ ' + (isNaN(num) ? 0 : num).toFixed(2).replace('.', ',');
    },

    // Lifecycle
    openAddModal: function () {
      this.showAddModal = true;
      this.addSearch = '';
      document.body.style.overflow = 'hidden';
      // Tabs-overflow-recalc nadat de modal is gerenderd
      setTimeout(function () {
        window.dispatchEvent(new CustomEvent('oe-modal-opened'));
      }, 80);
    },

    closeAddModal: function () {
      this.showAddModal = false;
      document.body.style.overflow = '';
    },

    // Catalog load (lazy bij init of bij eerste open)
    loadCatalog: function () {
      if (this.catalogLoaded) return;
      var self = this;
      var deur = '?deur=' + (this.catalogDeur === 'post' ? 'post' : 'ophalen');
      // Wijzigscherm: prijzen zoals de server ze voor deze bestelling rekent.
      var bestelling = this.catalogBestelling ? '&bestelling=' + encodeURIComponent(this.catalogBestelling) : '';
      Promise.all([
        fetch('/api/products/' + deur + bestelling, { credentials: 'same-origin' }).then(function (r) { return r.json(); }),
        fetch('/api/categories/' + deur, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).catch(function () { return []; }),
      ])
        .then(function (results) {
          var items = Array.isArray(results[0]) ? results[0] : (results[0].results || []);
          // Kaart per variant (per_variant.js): nooit het hoofdproduct als regel.
          self.catalog = window.perVariantCatalogus(items);
          self.categories = Array.isArray(results[1]) ? results[1] : (results[1].categories || results[1].results || []);
          self.catalogLoaded = true;
        })
        .catch(function () { self.catalog = []; self.categories = []; });
    },

    // Filtered view: respecteert search + selectedCategory.
    // Method (geen getter) zodat Object.assign-spread de reactiviteit behoudt.
    availableCatalog: function () {
      var search = (this.addSearch || '').toLowerCase().trim();
      var catId = this.selectedCategory;
      return this.catalog.filter(function (p) {
        if (catId !== null) {
          var cats = p.categories || [];
          var match = false;
          for (var k = 0; k < cats.length; k++) {
            // Categories is een lijst van {id, name, slug} objecten
            var c = cats[k];
            if ((typeof c === 'object' ? c.id : c) === catId) { match = true; break; }
          }
          if (!match) return false;
        }
        if (!search) return true;
        return (p.name || '').toLowerCase().indexOf(search) !== -1;
      });
    },

    // Lookup voor "in mandje"-badge
    qtyInLines: function (productId) {
      for (var i = 0; i < this.lines.length; i++) {
        if (this.lines[i].product_id === productId) return this.lines[i].quantity;
      }
      return 0;
    },

    // Klik op product: qty+1 als bestaand, anders nieuwe regel
    addProductToLines: function (productId) {
      var pid = parseInt(productId, 10);
      for (var j = 0; j < this.lines.length; j++) {
        if (this.lines[j].product_id === pid) {
          // Een vaste regel (cadeau, bezorgkosten) beheert de server: niet ophogen.
          if (!this.lines[j].vast) this.lines[j].quantity++;
          return;
        }
      }
      var product = null;
      for (var i = 0; i < this.catalog.length; i++) {
        if (this.catalog[i].id === pid) { product = this.catalog[i]; break; }
      }
      if (!product) return;
      this.lines.push({
        product_id: pid,
        name: product.name,
        quantity: 1,
        unit_price_eur: product.price || '0.00',
        image_url: product.image_small || product.image || '',
      });
    },
  };
};
