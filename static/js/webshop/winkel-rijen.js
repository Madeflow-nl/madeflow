/**
 * Winkelweergave "rijen": per categorie een rij producten op Alles
 * (docs/features/winkelweergave.md, proef 5 okt 2026).
 *
 * Puur rekenwerk op de al geladen productlijst; geen extra request per rij.
 * De template roept window.WinkelRijen aan vanuit de webshop()-component.
 *
 * Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  // Een categorie met zo weinig producten wordt geen schuifrij maar een rustig raster.
  var KLEIN = 3;

  function zitIn(product, catId) {
    var cats = product.categories || [];
    for (var i = 0; i < cats.length; i++) {
      if (cats[i].id === catId) return true;
    }
    return false;
  }

  // Volgorde binnen een categorie: category_orders, anders webshop_order, dan naam
  // (zelfde regel als filteredProducts in products-page.js).
  function volgorde(product, catId) {
    var co = product.category_orders;
    var sleutel = String(catId);
    if (co && co[sleutel] != null) return co[sleutel];
    return product.webshop_order != null ? product.webshop_order : 999999;
  }

  function inCategorie(products, catId) {
    return (products || [])
      .filter(function (p) { return zitIn(p, catId); })
      .sort(function (a, b) {
        var oa = volgorde(a, catId);
        var ob = volgorde(b, catId);
        if (oa !== ob) return oa - ob;
        return (a.name || '').localeCompare(b.name || '');
      });
  }

  /**
   * Rijen voor Alles: één per categorie (volgorde van de tabs), alleen met producten.
   * tabs = webshop().tabItems(); de Alles-tab zelf telt niet mee.
   */
  var _open = null;
  function openIds() {
    if (_open === null) {
      _open = [];
      var el = document.getElementById('winkel-open');
      if (el) {
        try { _open = JSON.parse(el.textContent) || []; } catch (e) { _open = []; }
      }
    }
    return _open;
  }

  function rijen(tabs, products) {
    var uit = [];
    (tabs || []).forEach(function (tab) {
      if (tab.is_alles) return;
      var lijst = inCategorie(products, tab.id);
      if (!lijst.length) return;
      // Open categorie (deur Brood, shop/services/deur.py): heel, als raster, niet als schuifrij.
      var open = openIds().indexOf(tab.id) !== -1;
      uit.push({ id: tab.id, name: tab.name, products: lijst, klein: open || lijst.length <= KLEIN });
    });
    return uit;
  }

  // Na een categoriekeuze terug naar boven de producten; niet animeren bij reduced motion.
  function naarBoven() {
    var anker = document.querySelector('[data-winkel-boven]');
    if (!anker) return;
    var rustig = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var top = Math.max(0, anker.getBoundingClientRect().top + window.pageYOffset - 90);
    window.scrollTo({ top: top, behavior: rustig ? 'auto' : 'smooth' });
  }

  /**
   * Stand van een schuifrij uit de meetwaarden: past alles al, staan we aan het
   * eind, of is er al geschoven. 2 px speling tegen afrondingen; links pas na 8 px.
   */
  function stand(links, breed, zicht) {
    var max = breed - zicht;
    return { pastAl: max <= 2, aanEind: links >= max - 2, nietBegin: links > 8 };
  }

  function bijwerken(sec) {
    var baan = sec.querySelector('.winkel-rij__baan');
    if (!baan) return;
    var s = stand(baan.scrollLeft, baan.scrollWidth, baan.clientWidth);
    sec.classList.toggle('past-al', s.pastAl);
    sec.classList.toggle('aan-eind', s.aanEind);
    sec.classList.toggle('niet-begin', s.nietBegin);
  }

  // Eén resize-luisteraar voor alle rijen: rijen komen en gaan met x-if.
  var luistert = false;
  function allesBijwerken() {
    var rijen = document.querySelectorAll('.winkel-rij');
    for (var i = 0; i < rijen.length; i++) bijwerken(rijen[i]);
  }

  /** Koppel pijltjes en scroll aan een rij (x-init op de section). */
  function rijInit(sec) {
    var baan = sec.querySelector('.winkel-rij__baan');
    if (!baan) return;
    var knoppen = sec.querySelectorAll('.winkel-stuiter');
    for (var i = 0; i < knoppen.length; i++) {
      knoppen[i].addEventListener('click', function (e) {
        var richting = parseInt(e.currentTarget.getAttribute('data-dir'), 10);
        var rustig = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        baan.scrollBy({ left: richting * baan.clientWidth * 0.8, behavior: rustig ? 'auto' : 'smooth' });
      });
    }
    baan.addEventListener('scroll', function () { bijwerken(sec); }, { passive: true });
    if (!luistert) {
      luistert = true;
      window.addEventListener('resize', allesBijwerken);
    }
    bijwerken(sec);
    // Foto's laden later in en maken de rij breder.
    setTimeout(function () { bijwerken(sec); }, 400);
  }

  // Hele zinnen uit de taalcatalogus; zonder catalogus NL (46T012).
  var ngettext = window.django && typeof django.ngettext === 'function'
    ? django.ngettext
    : function (een, meer, n) { return n === 1 ? een : meer; };
  var gettext = window.django && typeof django.gettext === 'function'
    ? django.gettext
    : function (s) { return s; };

  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  // "1 product" of "N producten": hele tekst, geen los geplakt meervoud.
  function aantal(n) {
    return zin(ngettext('%(aantal)s product', '%(aantal)s producten', n), { aantal: n });
  }

  // Knoppen naar een hele categorie. Kort (telefoon) en lang zijn elk een hele zin;
  // de template toont de passende, nooit een aangeplakt "in ...".
  function bekijkAlle(n, categorie) {
    var w = { aantal: n, categorie: categorie };
    return {
      kort: zin(ngettext('Bekijk %(aantal)s product', 'Bekijk alle %(aantal)s producten', n), w),
      lang: zin(ngettext(
        'Bekijk %(aantal)s product in %(categorie)s',
        'Bekijk alle %(aantal)s producten in %(categorie)s',
        n
      ), w),
      eind: zin(ngettext('Bekijk %(aantal)s', 'Bekijk alle %(aantal)s', n), w),
    };
  }

  var NL_EURO = new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' });
  // Paginataal via bedrag.js (46C002); NL blijft de eigen opmaak.
  var EURO = { format: function (n) { return (window.WinkelBedrag && window.WinkelBedrag.vreemd(n)) || NL_EURO.format(n); } };

  function gewichtTekst(gram) {
    if (gram >= 1000) return String(gram / 1000).replace('.', ',') + ' kg';
    return gram + ' g';
  }

  /**
   * Kiloprijs op de kaart: "500 g · € 6,90/kg". Alleen met een gewicht in grammen
   * (stuksproducten hebben er geen). Bij varianten die van de laagste prijs, net
   * als "Vanaf" op de kaart. Het getoonde gewicht volgt weight_display als de
   * bakker dat invulde.
   */
  function kilo(product) {
    var varianten = (product.variants || []).filter(function (v) { return !isNaN(parseFloat(v.price)); });
    var gram = product.weight_grams;
    var prijs = parseFloat(product.price);
    var tekst = product.weight_display;
    if (varianten.length) {
      var goedkoopste = varianten.reduce(function (a, b) { return parseFloat(b.price) < parseFloat(a.price) ? b : a; });
      gram = goedkoopste.weight_grams || (varianten.length === 1 ? product.weight_grams : null);
      prijs = parseFloat(goedkoopste.price);
      tekst = goedkoopste.weight_display || (varianten.length === 1 ? product.weight_display : '');
    }
    if (!gram || !prijs) return '';
    return (tekst || gewichtTekst(gram)) + ' \u00b7 ' + EURO.format(prijs / gram * 1000) + '/kg';
  }

  // Kiloprijs in het productvenster: van het gekozen formaat, anders als op de kaart.
  function kiloVenster(product, variant) {
    if (!product) return '';
    if (!variant) return kilo(product);
    return kilo({ price: variant.price, weight_grams: variant.weight_grams, weight_display: variant.weight_display });
  }

  /**
   * Tekst van de knop in het productvenster: "In mandje · € 12,50" (bedrag =
   * prijs x aantal van het gekozen formaat). Zonder keuze of zonder voorraad
   * de bestaande teksten; op = de tekst van de bakker (Tenant.tekst_even_op).
   */
  function vensterKnop(product, variant, bedrag, tekstOp) {
    if (!product) return '';
    if (product.is_available === false) return gettext('Niet beschikbaar');
    if (product.badge_type === 'soldout') return tekstOp || gettext('Uitverkocht');
    if (product.variants && product.variants.length > 0 && !variant) return gettext('Kies een formaat');
    if (!(bedrag > 0)) return gettext('In mandje');
    // Hele zin met het bedrag als placeholder (46T016); de bedragnotatie blijft NL.
    return zin(gettext('In mandje \u00b7 %(bedrag)s'), { bedrag: EURO.format(bedrag) });
  }

  window.WinkelRijen = {
    kiloVenster: kiloVenster,
    vensterKnop: vensterKnop,
    aantal: aantal,
    bekijkAlle: bekijkAlle,
    kilo: kilo,
    rijen: rijen,
    inCategorie: inCategorie,
    naarBoven: naarBoven,
    stand: stand,
    rijInit: rijInit,
    KLEIN: KLEIN,
  };
})();
