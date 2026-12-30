/**
 * Melding boven het mandje als een dagwissel iets weghaalt (docs/features/uitverkocht-duidelijk.md, B).
 *
 * De productpagina kort het mandje na een dagwissel stil (products-page.js
 * `_validateCartAfterDateSwitch`). Die roept `MandjeGekort.meld(voor, na)` aan met
 * de mandje-stand van vlak ervoor en erna; deze module maakt er zinnen van en
 * bewaart de vorige dag plus de vorige stand voor "Toch liever <dag>".
 *
 * "Toch liever" zet terug wat er gekort is en vraagt de datumbalk om de vorige dag
 * (`kies-dag`). Alleen de gekorte regels komen terug (met hun stand van de vorige
 * dag); wat de klant daarna veranderde of toevoegde, blijft staan. Is die dag inmiddels ook vol, dan kort de gewone dag-check
 * opnieuw en meldt dat; dat gebeurt alleen na een klik, dus geen lus.
 *
 * Kort de dag-check niets maar is de dag toch vol voor dit mandje (`meldVol`),
 * dan zegt een algemene zin dat; ook dan met "Toch liever".
 *
 * Opslag geblokkeerd (Safari privé): de productpagina vangt de fout al af en
 * roept niets aan; zonder vorige dag geen terugknop. Een melding, geen toast:
 * hij blijft staan tot de klant hem sluit of de dag weer wisselt.
 *
 * Paginataal (49T029): hele zinnen uit de JS-catalogus, de dag via Intl. Zonder catalogus of
 * in NL woordelijk de vaste Nederlandse tekst.
 *
 * Safari 14 / iOS 14 baseline: var/function, geen `?.`, `??`.
 */
(function () {
  'use strict';

  var DAGEN = ['zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'];
  var MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli',
    'augustus', 'september', 'oktober', 'november', 'december'];

  var dj = window.django || {};
  function gettext(t) { return typeof dj.gettext === 'function' ? dj.gettext(t) : t; }
  function vul(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  /** Datum in de paginataal via Intl; '' in NL, zonder Intl of bij een fout (NL-terugval). */
  function inTaal(d) {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    if (taal.indexOf('nl') === 0 || !window.Intl) return '';
    try {
      return d.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, { weekday: 'long', day: 'numeric', month: 'long' });
    } catch (e) { return ''; }
  }

  function dagTekst(iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
    if (!m) return '';
    var d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
    return inTaal(d) || DAGEN[d.getDay()] + ' ' + d.getDate() + ' ' + MAANDEN[d.getMonth()];
  }

  function sleutel(item) {
    return item.cart_key || String(item.product_id);
  }

  var huidigeDag = '';
  try { huidigeDag = new URLSearchParams(window.location.search).get('date') || ''; } catch (e) { /* oude browser */ }
  var wisselVan = '';  // de dag van vóór de laatste echte wissel; leeg = geen wissel

  window.addEventListener('date-changed', function (e) {
    var dag = (e && e.detail && e.detail.date) || '';
    wisselVan = dag !== huidigeDag ? huidigeDag : '';
    huidigeDag = dag;
  });

  /** De zinnen voor wat er tussen *voor* en *na* uit het mandje ging of minder werd; zonder *dag* "deze dag". */
  function zinnen(voor, na, dag) {
    var nu = {};
    for (var i = 0; i < na.length; i++) nu[sleutel(na[i])] = na[i].quantity;
    var uit = [];
    for (var j = 0; j < voor.length; j++) {
      var item = voor[j];
      var over = nu[sleutel(item)] || 0;
      if (over >= item.quantity) continue;
      var w = { dag: dag, naam: item.name, aantal: over };
      if (over === 0) {
        uit.push(vul(dag ? gettext('Op %(dag)s is %(naam)s op. We hebben het uit je mandje gehaald.')
          : gettext('Op deze dag is %(naam)s op. We hebben het uit je mandje gehaald.'), w));
      } else {
        uit.push(vul(dag ? gettext('Op %(dag)s is er nog %(aantal)s %(naam)s. We hebben je aantal aangepast.')
          : gettext('Op deze dag is er nog %(aantal)s %(naam)s. We hebben je aantal aangepast.'), w));
      }
    }
    return uit;
  }

  /** De regels uit *voor* die in *na* minder werden of weg zijn, met hun stand van *voor*. */
  function gekorteRegels(voor, na) {
    var nu = {};
    for (var i = 0; i < na.length; i++) nu[sleutel(na[i])] = na[i].quantity;
    return voor.filter(function (item) { return (nu[sleutel(item)] || 0) < item.quantity; });
  }

  /** *nu* plus de regels uit *vorig* (alleen de gekorte): terug op hun vorige stand. */
  function zetGekortTerug(nu, vorig) {
    var plek = {};
    for (var i = 0; i < nu.length; i++) plek[sleutel(nu[i])] = i;
    for (var j = 0; j < vorig.length; j++) {
      var item = vorig[j];
      var k = plek[sleutel(item)];
      if (k === undefined) {
        nu.push(item);
      } else if (nu[k].quantity < item.quantity) {
        nu[k] = item;
      }
    }
    return nu;
  }

  function store() {
    return window.Alpine && Alpine.store('mandjeGekort');
  }

  document.addEventListener('alpine:init', function () {
    Alpine.store('mandjeGekort', {
      zinnen: [],
      terugDag: '',
      _vorigMandje: null,

      get terugTekst() {
        return this.terugDag ? vul(gettext('Toch liever %(dag)s'), { dag: dagTekst(this.terugDag) }) : '';
      },

      sluit: function () {
        this.zinnen = [];
      },

      terug: function () {
        var dag = this.terugDag;
        var mandje = this._vorigMandje;
        this.zinnen = [];
        if (!dag) return;
        if (mandje) {
          try {
            var nu = JSON.parse(localStorage.getItem('cart') || '[]');
            localStorage.setItem('cart', JSON.stringify(zetGekortTerug(Array.isArray(nu) ? nu : [], mandje)));
          } catch (e) {
            return;  // opslag geblokkeerd: dan ook de dag niet terugzetten
          }
          window.dispatchEvent(new CustomEvent('cart-updated'));
        }
        window.dispatchEvent(new CustomEvent('kies-dag', { detail: { date: dag } }));
      }
    });
  });

  window.addEventListener('date-changed', function () {
    var s = store();
    if (s) s.zinnen = [];  // nieuwe dag: oude melding klopt niet meer
  });

  window.MandjeGekort = {
    /** Na het korten: *voor* en *na* zijn de mandje-regels (arrays). */
    meld: function (voor, na) {
      var s = store();
      if (!s || !Array.isArray(voor) || !Array.isArray(na)) return;
      var regels = zinnen(voor, na, dagTekst(huidigeDag));
      if (regels.length === 0) return;
      s.zinnen = regels;
      s.terugDag = wisselVan;
      s._vorigMandje = wisselVan ? gekorteRegels(voor, na) : null;
    },
    /**
     * Na een dagwissel zonder korten: past het mandje er toch niet (een tekort dat
     * alleen samen geldt, zoals een gedeelde bak), dan zegt de melding dat, zonder
     * pot of kilo's. De checkout-kaart legt uit wat er kan.
     */
    meldVol: function (mandje) {
      var s = store();
      var vol = window.CartAvailability && CartAvailability.isMandjeVol(huidigeDag);
      if (!s || !vol || !Array.isArray(mandje) || mandje.length === 0) return;
      s.zinnen = [vul(gettext('Op %(dag)s is niet alles uit je mandje meer te krijgen. Bij afrekenen zie je wat er kan.'),
        { dag: dagTekst(huidigeDag) })];
      s.terugDag = wisselVan;
      s._vorigMandje = null;  // niets gekort: terug is alleen de dag, het mandje blijft zoals het is
    },
    /**
     * Een productlink (winkelpagina, deur Brood) voor een dag waarop het product niet te
     * koop is: zeg dat, met de dagen waarop het wel kan. Geen terugknop, het mandje blijft.
     */
    nietOpDag: function (product) {
      var s = store();
      if (!s || !product || !huidigeDag) return;
      var d = product.available_days;
      var dagen = (d && d.length && window.CartAvailability) ? CartAvailability.formatDaysTaal(d) : '';
      var zin = dagen
        ? gettext('%(naam)s is er niet op %(dag)s. Je kunt het bestellen voor %(dagen)s.')
        : gettext('%(naam)s is er niet op %(dag)s. Kies een andere dag.');
      s.zinnen = [vul(zin, { naam: product.name, dag: dagTekst(huidigeDag), dagen: dagen })];
      s.terugDag = '';
      s._vorigMandje = null;
    },
    zinnen: zinnen,
    dagTekst: dagTekst
  };
})();
