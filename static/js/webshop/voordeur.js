/**
 * Voordeur: de eerste "In mandje" zonder dag vraagt eerst de dag (docs/features/uitverkocht-duidelijk.md, C).
 *
 * Alleen als de server de vlag zet (`#voordeur-aan`: "Eerst de dag vragen" aan,
 * geen post zonder dag, geen voorbeeldlink of demo-rondleiding). Rondkijken
 * blijft vrij. `products-page.js` vraagt in `addToCart` of het product moet
 * wachten; zo ja, dan onthoudt deze module het en opent het dagpaneel met de kop
 * "Voor welke dag?". Na het kiezen herlaadt de catalogus voor die dag, en dan
 * gaat het product erin met de beschikbaarheid van die dag. Paneel dicht zonder
 * kiezen: niets in het mandje.
 *
 * Een link naar een product dat vandaag nog niet te bestellen is (`available_from`
 * in de toekomst, bv. kerststol vanaf 1 december) opent meteen het dagpaneel; de
 * kalender telt het wachtende product mee (`wachtendId`), dus dagen ervoor zijn
 * rood met de reden. Na het kiezen opent het productpaneel voor die dag.
 *
 * Boekingen (eigen dagkeuze), recepten (per mail, geen dag) en een gekozen dag
 * (`?date` in de URL, zoals de datumbalk hem zet) gaan er gewoon langs.
 * Herbestellen loopt buiten `addToCart`.
 *
 * Safari 14 / iOS 14 baseline: var/function, geen `?.`, `??`.
 */
(function () {
  'use strict';

  var wacht = null;        // het product dat op een dag wacht
  var dagGekozen = false;  // er kwam een dag terwijl het wachtte

  // Letterlijke gettext-aanroepen, zodat de extractie ze vindt; zonder catalogus NL (26T009).
  var gettext = window.django && typeof django.gettext === 'function' ? django.gettext : function (s) { return s; };

  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  // NL: de bestaande dagtekst van het mandje. Andere paginataal: dagnaam via Intl in die taal.
  function dagLabel(dag) {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dag || '');
    if (taal.indexOf('nl') !== 0 && m && window.Intl) {
      var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
      try {
        return d.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { weekday: 'long', day: 'numeric', month: 'long' });
      } catch (e) { /* onbekende taal: terug naar NL */ }
    }
    return window.MandjeGekort ? MandjeGekort.dagTekst(dag) : dag;
  }

  function aan() {
    var el = document.getElementById('voordeur-aan');
    if (!el) return false;
    try { return JSON.parse(el.textContent) === true; } catch (e) { return false; }
  }

  function heeftDag() {
    try { return !!new URLSearchParams(window.location.search).get('date'); } catch (e) { return true; }
  }

  function melding(zin) {
    var s = window.Alpine && Alpine.store('mandjeGekort');
    if (!s) return;
    s.zinnen = [zin];
    s.terugDag = '';
  }

  window.addEventListener('date-changed', function (e) {
    if (wacht && e && e.detail && e.detail.date) dagGekozen = true;
  });

  // Het paneel ging dicht (_date_bar.html). Een dagkeuze sluit het ook, maar die
  // komt in dezelfde tik binnen; pas daarna weten we of er gekozen is. Dicht zonder
  // kiezen: de kalender rekent weer zonder het wachtende product (date-picker.js).
  window.addEventListener('voordeur-dicht', function () {
    setTimeout(function () {
      if (!dagGekozen && wacht) {
        wacht = null;
        window.dispatchEvent(new CustomEvent('voordeur-los'));
      }
    }, 0);
  });

  function vraagDag(product, w) {
    w.productId = product.id;
    w.naam = product.name;
    wacht = w;
    dagGekozen = false;
    window.dispatchEvent(new CustomEvent('open-date-picker', { detail: { voordeur: true } }));
  }

  window.Voordeur = {
    /** Id van het product dat nu op een dag wacht, anders null (cart-availability.js). */
    wachtendId: function () {
      return wacht ? wacht.productId : null;
    },

    /** true = het product wacht op een dag (paneel open), addToCart stopt hier. */
    wachtOpDag: function (comp, product, variant, qty, customText, customTextFee) {
      if (!aan() || heeftDag() || product.is_boeking || product.is_digitaal) return false;
      vraagDag(product, {
        variantId: variant ? variant.id : null,
        qty: qty,
        customText: customText,
        customTextFee: customTextFee,
        opties: (comp.detailOptions || []).slice()
      });
      return true;
    },

    /**
     * Link naar een product dat vandaag nog niet te bestellen is (kerststol vanaf
     * 1 december, nieuwsbrief): eerst de dag vragen, daarna het productpaneel van die
     * dag openen. Zonder dag in de catalogus zou "In mandje" anders een dag
     * aanbieden waarop het product er niet is. true = de dagkiezer is open.
     */
    linkVraagtDag: function (product, variantId) {
      if (!aan() || heeftDag() || product.is_boeking || product.is_digitaal) return false;
      if (!window.CartAvailability || !CartAvailability.nogNietBestelbaar(product)) return false;
      vraagDag(product, { variantId: variantId || null, openen: true });
      return true;
    },

    /** Na het herladen van de catalogus voor *dag*: het wachtende product erin. */
    naHerladen: function (comp, dag) {
      if (!wacht || !dagGekozen || !dag) return;
      var w = wacht;
      wacht = null;
      dagGekozen = false;
      var product = null;
      for (var i = 0; i < comp.products.length; i++) {
        if (comp.products[i].id === w.productId) product = comp.products[i];
      }
      if (!product) {
        // Niet stil niets doen: zeggen dat het die dag niet kan.
        melding(zin(gettext('%(naam)s is er niet op %(dag)s. Kies een andere dag.'), { naam: w.naam, dag: dagLabel(dag) }));
        return;
      }
      if (w.openen) {
        comp.openDetailPanel(product);
        if (w.variantId && typeof comp._kiesVariant === 'function') comp._kiesVariant(product, w.variantId);
        return;
      }
      var variant = null;
      if (w.variantId) {
        var varianten = product.variants || [];
        for (var j = 0; j < varianten.length; j++) {
          if (varianten[j].id === w.variantId) variant = varianten[j];
        }
        if (!variant) return;
      }
      var naam = product.name + (variant ? ' (' + variant.variant_name + ')' : '');
      var dagTekst = dagLabel(dag);
      var av = (variant || product).availability;
      var qty = w.qty;
      if (av && av.available != null) qty = Math.min(qty, av.available);
      if ((av && av.sold_out) || qty <= 0) {
        melding(zin(gettext('Op %(dag)s is %(naam)s op.'), { dag: dagTekst, naam: naam }));
        return;
      }
      var oudVariant = comp.detailVariant;
      var oudOpties = comp.detailOptions;
      comp.detailVariant = variant;
      comp.detailOptions = w.opties;
      try {
        comp.addToCart(product, qty, w.customText, w.customTextFee);
      } finally {
        comp.detailVariant = oudVariant;
        comp.detailOptions = oudOpties;
      }
      if (window.innerWidth >= 960) comp.showToast(zin(gettext('%(naam)s toegevoegd voor %(dag)s'), { naam: naam, dag: dagTekst }));
    }
  };
})();
