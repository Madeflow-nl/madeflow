/**
 * Knopje "Eerder besteld" in de kop van de winkelweergave "rijen"
 * (docs/features/winkelweergave.md, proef 5 okt 2026).
 *
 * De lijst (product-id + keer besteld, laatst eerst) komt van de server
 * (json_script `winkel-eerder`); naam, foto, prijs en voorraad uit de catalogus
 * die al op de pagina staat ($store.winkel). Toevoegen en openen gaan via events
 * naar de winkel-component, zodat er één pad naar het mandje is.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  var VINKJE_MS = 1400;
  // Teksten via de JS-catalogus van de pagina (46T030); zonder catalogus NL.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  var ngettext = typeof dj.ngettext === 'function'
    ? dj.ngettext : function (a, b, n) { return n === 1 ? a : b; };

  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }
  var NL_EURO = new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' });
  // Paginataal via bedrag.js (46C002); NL blijft de eigen opmaak.
  var EURO = { format: function (n) { return (window.WinkelBedrag && window.WinkelBedrag.vreemd(n)) || NL_EURO.format(n); } };

  function leesLijst() {
    var el = document.getElementById('winkel-eerder');
    if (!el) return [];
    try {
      var data = JSON.parse(el.textContent);
      return Array.isArray(data) ? data : [];
    } catch (e) {
      return [];
    }
  }

  function isOp(p) {
    if (p.is_available === false || p.badge_type === 'soldout') return true;
    return !!(p.availability && p.availability.sold_out);
  }

  /** Regels voor het lijstje: alleen producten die deze winkel nu nog toont. Puur. */
  function regels(lijst, producten) {
    var uit = [];
    (lijst || []).forEach(function (r) {
      var p = (producten || []).filter(function (x) { return x.id === r.id; })[0];
      if (p) uit.push({ product: p, keer: r.keer, op: isOp(p) });
    });
    return uit;
  }

  /** "€ 3,45 · 2 keer besteld", of "Even op" (de tekst van de bakker). Puur. */
  function subregel(regel, tekstOp) {
    if (regel.op) return tekstOp || gettext('Uitverkocht');
    var prijs = parseFloat(regel.product.price);
    var keer = zin(
      ngettext('%(aantal)s keer besteld', '%(aantal)s keer besteld', regel.keer),
      { aantal: regel.keer }
    );
    return prijs ? EURO.format(prijs) + ' · ' + keer : keer;
  }

  window.eerderBesteld = function (tekstOp) {
    var lijst = leesLijst();
    var timer = null;
    return {
      open: false,
      toegevoegd: null,
      regels: function () {
        var store = window.Alpine && window.Alpine.store ? window.Alpine.store('winkel') : null;
        return regels(lijst, store ? store.producten : []);
      },
      zichtbaar: function () { return this.regels().length > 0; },
      sub: function (r) { return subregel(r, tekstOp); },
      plusLabel: function (r) { return zin(gettext('%(naam)s in je mandje'), { naam: r.product.name }); },
      openProduct: function (r) {
        this.open = false;
        window.dispatchEvent(new CustomEvent('winkel-open-product', { detail: r.product.id }));
      },
      // Plusje: 1 in het mandje met een vinkje; met een formaatkeuze eerst het venster.
      plus: function (r) {
        if (r.op) return;
        var self = this;
        window.dispatchEvent(new CustomEvent('winkel-voeg-toe', { detail: r.product.id }));
        this.toegevoegd = r.product.id;
        clearTimeout(timer);
        timer = setTimeout(function () { self.toegevoegd = null; }, VINKJE_MS);
      },
    };
  };

  window.EerderBesteld = { regels: regels, subregel: subregel, leesLijst: leesLijst };
})();
