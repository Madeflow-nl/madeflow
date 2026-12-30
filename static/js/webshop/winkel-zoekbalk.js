/**
 * Zoekbalk van de winkelweergave "rijen" (docs/features/winkelweergave.md).
 *
 * Het UI-deel bovenop window.WinkelZoeker: suggesties tijdens typen, pijltjes,
 * Enter, Esc, wis-knop, sneltoets "/", resultaten en ?zoek=. Wordt door
 * winkelWeergave() (winkel-categorievak.js) in dezelfde component gemengd.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var MAX_PRODUCTEN = 6;

  // Hele zinnen uit de taalcatalogus; zonder catalogus NL (46T011).
  var ngettext = window.django && typeof django.ngettext === 'function'
    ? django.ngettext
    : function (een, meer, n) { return n === 1 ? een : meer; };

  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  // Knop onder de suggesties: "Toon het resultaat voor ..." of "Toon alle N resultaten voor ...".
  function toonAllesTekst(aantal, zoekterm) {
    return zin(ngettext(
      'Toon het resultaat voor “%(zoekterm)s”',
      'Toon alle %(aantal)s resultaten voor “%(zoekterm)s”',
      aantal
    ), { aantal: aantal, zoekterm: zoekterm });
  }

  // Naam in drie stukken rond het eerste zoekwoord, voor <mark> zonder x-html.
  function markeerDelen(naam, q) {
    var tekst = String(naam || '');
    var t = String(q || '').trim().toLowerCase().split(/\s+/)[0];
    var i = t ? tekst.toLowerCase().indexOf(t) : -1;
    if (i < 0) return [tekst, '', ''];
    return [tekst.slice(0, i), tekst.slice(i, i + t.length), tekst.slice(i + t.length)];
  }

  // Synoniemgroepen van de bakker (json_script in products.html); leeg bij fout.
  function leesSynoniemen() {
    var el = document.getElementById('winkel-synoniemen');
    if (!el) return [];
    try {
      var data = JSON.parse(el.textContent);
      return Array.isArray(data) ? data : [];
    } catch (e) {
      return [];
    }
  }

  // Chips bij niets gevonden: de producten, dan één categorie (van het eerste
  // product, anders de eerste categorie van de winkel). Puur.
  function suggesties(producten, tabs) {
    var uit = (producten || []).map(function (p) {
      return { sleutel: 'p' + p.id, naam: p.name, product: p };
    });
    var cats = (tabs || []).filter(function (t) { return !t.is_alles; });
    var eerste = producten && producten[0] && producten[0].categories ? producten[0].categories[0] : null;
    var cat = eerste ? cats.filter(function (t) { return t.id === eerste.id; })[0] : null;
    cat = cat || cats[0];
    if (cat) uit.push({ sleutel: 'c' + cat.id, naam: cat.name, categorie: cat });
    return uit;
  }

  function data() {
    // Buiten de reactieve data: een cache die tijdens het renderen wordt gevuld,
    // mag geen nieuwe render uitlokken.
    var cache = null;
    return {
      q: '',
      zoekOpen: false,
      actief: -1,

      zoekInit: function () {
        var zoek = (new URLSearchParams(window.location.search).get('zoek') || '').trim();
        if (!zoek) return;
        this.q = zoek;
        if (this.zoekTreffers().prods.length) this.zoekResultaat = zoek;
        else this.zoekOpen = true;
      },

      zoekTreffers: function (query) {
        var term = query === undefined ? this.q : query;
        if (cache && cache.term === term && cache.products === this.products) return cache.uit;
        var uit = window.WinkelZoeker.zoek(
          this.products, this.tabItems(), term, leesSynoniemen(), document.documentElement.lang
        );
        cache = { term: term, products: this.products, uit: uit };
        return uit;
      },

      zoekProducten: function () { return this.zoekTreffers().prods.slice(0, MAX_PRODUCTEN); },

      // Alle opties in volgorde van de lijst: eerst categorieën, dan producten.
      zoekOpties: function () {
        var t = this.zoekTreffers();
        return t.cats.map(function (c) { return { type: 'cat', c: c }; })
          .concat(this.zoekProducten().map(function (p) { return { type: 'p', p: p }; }));
      },

      lijstOpen: function () {
        return this.zoekOpen && this.q.trim().length >= window.WinkelZoeker.MIN_TEKENS;
      },

      typen: function () {
        this.zoekOpen = true;
        this.actief = -1;
        this.catOpen = false;
      },

      pijl: function (stap) {
        var n = this.zoekOpties().length;
        this.zoekOpen = true;
        this.actief = Math.max(-1, Math.min(n - 1, this.actief + stap));
      },

      kiesOptie: function (i) {
        if (i < 0) {
          if (!this.zoekTreffers().prods.length) return;
          this.zoekResultaat = this.q.trim();
          this.zoekOpen = false;
          window.WinkelRijen.naarBoven();
          return;
        }
        var o = this.zoekOpties()[i];
        if (!o) return this.kiesOptie(-1);
        if (o.type === 'cat') {
          this.wisZoeken();
          this.selectedCategory = o.c.id;
          window.WinkelRijen.naarBoven();
        } else {
          this.zoekOpen = false;
          this.openDetailPanel(o.p);
        }
      },

      wisZoeken: function () {
        this.q = '';
        this.zoekResultaat = '';
        this.zoekOpen = false;
        this.actief = -1;
      },

      sneltoets: function (e) {
        var tag = document.activeElement ? document.activeElement.tagName : '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        e.preventDefault();
        if (this.$refs.zoekveld) this.$refs.zoekveld.focus();
      },

      markeer: function (naam) { return markeerDelen(naam, this.q); },

      toonAllesTekst: function () {
        return toonAllesTekst(this.zoekTreffers().prods.length, this.q.trim());
      },

      // Niets gevonden: 2 vaak gekozen producten en de categorie van de populairste.
      nietsSuggesties: function () {
        if (!window.WinkelMandje) return [];
        var ps = window.WinkelMandje.vaakGekozen(this.products, window.WinkelMandje.populairIds(), 2);
        return suggesties(ps, this.tabItems());
      },

      kiesSuggestie: function (s) {
        this.zoekOpen = false;
        if (s.product) {
          this.openDetailPanel(s.product);
        } else {
          this.kiesCategorie(s.categorie);
        }
      },
    };
  }

  window.WinkelZoekbalk = {
    data: data,
    markeerDelen: markeerDelen,
    toonAllesTekst: toonAllesTekst,
    suggesties: suggesties,
    MAX_PRODUCTEN: MAX_PRODUCTEN,
  };
})();
