/**
 * Winkelweergave "rijen": categorievak met tegels en het kruimelpad
 * (docs/features/winkelweergave.md, proef 5 okt 2026).
 *
 * window.winkelWeergave() is de geneste Alpine-component binnen webshop();
 * `this` ziet daardoor ook products, categories, selectedCategory en tabItems().
 * Pure hulpfuncties staan los op window.WinkelVak (testbaar zonder Alpine).
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  // Vaste teksten uit de taalcatalogus; zonder catalogus NL (46T013).
  var gettext = window.django && typeof django.gettext === 'function'
    ? django.gettext
    : function (s) { return s; };

  function zitIn(product, catId) {
    var cats = product.categories || [];
    for (var i = 0; i < cats.length; i++) {
      if (cats[i].id === catId) return true;
    }
    return false;
  }

  function producten(lijst, tab) {
    if (tab.is_alles) return lijst || [];
    return (lijst || []).filter(function (p) { return zitIn(p, tab.id); });
  }

  // Tegelfoto: het eerste product met een foto; leeg = rustig vlak met de naam.
  function foto(lijst, tab) {
    var ps = producten(lijst, tab);
    for (var i = 0; i < ps.length; i++) {
      if (ps[i].image) return ps[i].image_small || ps[i].image;
    }
    return '';
  }

  // ?categorie=<slug>: alleen een categorie die deze winkel echt toont, anders null (Alles).
  function uitUrl(categories, zoekString) {
    var slug = new URLSearchParams(zoekString || '').get('categorie');
    if (!slug) return null;
    for (var i = 0; i < (categories || []).length; i++) {
      if (categories[i].slug === slug) return categories[i].id;
    }
    return null;
  }

  window.WinkelVak = { producten: producten, foto: foto, uitUrl: uitUrl };

  // Gedeelde catalogus voor de kop (Eerder besteld) en de lade (Vaak gekozen).
  document.addEventListener('alpine:init', function () {
    window.Alpine.store('winkel', { producten: [] });
  });

  window.winkelWeergave = function () {
    var basis = {
      catOpen: false,
      zoekResultaat: '',

      init: function () {
        var id = uitUrl(this.categories, window.location.search);
        if (id !== null) this.selectedCategory = id;
        if (this.zoekInit) this.zoekInit();
        this.deelProducten();
        // Productvenster open: focus op het kruisje, zodat Esc en Tab meteen werken.
        if (this.$watch) this.$watch('selectedProduct', function (p) {
          if (!p) return;
          window.setTimeout(function () {
            var x = document.querySelector('.detail-panel .detail-close');
            if (x) x.focus();
          }, 50);
        });
      },

      // De lade (eigen component) kiest "Vaak gekozen" uit dezelfde catalogus en
      // opent het productvenster via een event.
      deelProducten: function () {
        var self = this;
        if (!window.Alpine || !this.$watch) return;
        // De store bestaat al (alpine:init hieronder), zodat de kop en de lade
        // meeveranderen; alleen de inhoud vervangen, niet de store zelf.
        window.Alpine.store('winkel').producten = this.products;
        this.$watch('products', function (lijst) { window.Alpine.store('winkel').producten = lijst; });
        window.addEventListener('winkel-open-product', function (e) {
          var p = (self.products || []).filter(function (x) { return x.id === e.detail; })[0];
          if (p) self.openDetailPanel(p);
        });
        // Plusje bij "Eerder besteld": één stuk, of het venster als er eerst een keuze
        // is of als het een boeking is (die gaat altijd via de boeklink, net als de kaart).
        window.addEventListener('winkel-voeg-toe', function (e) {
          var p = (self.products || []).filter(function (x) { return x.id === e.detail; })[0];
          if (!p) return;
          if (self.isBoeking(p) || self.heeftKeuze(p) || p.allows_custom_text) self.openDetailPanel(p);
          else self.addToCart(p, 1);
        });
      },

      huidigeCategorie: function () {
        if (this.selectedCategory === null) return gettext('Alle producten');
        var id = this.selectedCategory;
        var cat = (this.categories || []).filter(function (c) { return c.id === id; })[0];
        return cat ? cat.name : '';
      },

      vakTekst: function () {
        return this.zoekResultaat ? gettext('Zoekresultaten') : this.huidigeCategorie();
      },

      tegelActief: function (tab) {
        if (this.zoekResultaat) return false;
        return tab.is_alles ? this.selectedCategory === null : this.selectedCategory === tab.id;
      },

      openVak: function () {
        this.catOpen = true;
        this.zoekOpen = false;
        var self = this;
        this.$nextTick(function () {
          var actief = self.$root.querySelector('.winkel-tegel.is-actief') || self.$root.querySelector('.winkel-tegel');
          if (actief) actief.focus();
        });
      },

      sluitVak: function () {
        if (!this.catOpen) return;
        this.catOpen = false;
        if (this.$refs.vak) this.$refs.vak.focus();
      },

      kiesCategorie: function (tab) {
        this.selectedCategory = tab.is_alles ? null : tab.id;
        // Een categorie kiezen beëindigt een zoekopdracht.
        if (this.wisZoeken) this.wisZoeken();
        else this.zoekResultaat = '';
        this.sluitVak();
        window.WinkelRijen.naarBoven();
      },

      catAantal: function (tab) { return producten(this.products, tab).length; },
      catFoto: function (tab) { return foto(this.products, tab); },
    };
    // De zoekbalk (winkel-zoekbalk.js) deelt deze component met het vak.
    return window.WinkelZoekbalk ? Object.assign(basis, window.WinkelZoekbalk.data()) : basis;
  };
})();
