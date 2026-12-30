/**
 * "In het mandje" op de productpagina in het webshopjasje (ADR-0016, docs/features/winkelpaginas.md).
 *
 * De knop is een gewone link (de bestellink van de server). Met JavaScript gaat de gekozen
 * zak direct in hetzelfde mandje als in het assortiment (mandje-toevoegen.js), met het
 * product zoals de catalogus-API het geeft: zelfde prijs, btw en beschikbaarheid als daar.
 *
 * Vers brood met "Eerst de dag vragen" (data-dag-eerst): met het dagvenster
 * (data-dagvenster, winkel-dagvenster.js) kiest de klant afhaalpunt en dag op de pagina zelf;
 * de dag gaat als checkout_preselect mee, zoals de datumbalk hem bewaart. Een eerder gekozen
 * dag die nog geldt wordt hergebruikt. Zonder venster (zakelijk, winkel dicht) blijft de link:
 * via de deur Brood naar dag en afhaalpunt, en daarna opent dit product.
 *
 * De link blijft ook de route als:
 *  - het product of de zak niet in de catalogus staat, op is, of een keuze nodig heeft
 *    (opties, boeking): het paneel in het assortiment laat die staat zien.
 *
 * Meldingen in de paginataal (46T023): hele zinnen uit de JS-catalogus met benoemde
 * placeholders; de dag komt uit WinkelDagvenster.dagTekst (Intl). Zonder catalogus NL.
 *
 * Safari 14 / iOS 14 baseline: var/function, geen `?.`, `??`.
 */
(function () {
  'use strict';

  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  var knop = document.querySelector('[data-winkel-knop][data-product]');
  if (!knop || !window.fetch || !window.MandjeToevoegen) return;
  var metDag = knop.getAttribute('data-dag-eerst') === '1';
  if (metDag && (knop.getAttribute('data-dagvenster') !== '1' || !window.WinkelDagvenster)) return;

  var productId = parseInt(knop.getAttribute('data-product'), 10);
  var melding = document.querySelector('[data-winkel-melding]');
  var catalogus = null;

  function haal(url) {
    return fetch(url, { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : []; })
      .catch(function () { return []; });
  }

  function laad() {
    if (!catalogus) catalogus = haal('/api/products/');
    return catalogus;
  }

  /** De zak die de klant op de pagina ziet: de aangevinkte, anders die van de knop (één zak). */
  function gekozenZak() {
    var radio = document.querySelector('[data-winkel-keuze] input[name="gewicht"]:checked');
    var bron = radio || knop;
    return parseInt(bron.getAttribute('data-variant'), 10);
  }

  function vind(lijst, id) {
    for (var i = 0; i < lijst.length; i++) if (lijst[i].id === id) return lijst[i];
    return null;
  }

  /**
   * Product en zak klaar om toe te voegen, of null als de link het beter doet.
   * *zonderVoorraad*: de catalogus zonder dag zegt nog niets over de voorraad van vers
   * brood; die toetst opDag met de catalogus van de gekozen dag.
   */
  function kies(producten, zonderVoorraad) {
    var product = vind(producten || [], productId);
    if (!product || product.is_boeking || (product.options && product.options.length)) return null;
    var varianten = product.variants || [];
    var variant = null;
    if (varianten.length) {
      // Precies de zak die de klant ziet; staat die niet (zo) in de catalogus, dan de link.
      // Nooit een andere zak kiezen dan op de pagina staat.
      variant = vind(varianten, gekozenZak());
      if (!variant) return null;
    }
    var bron = variant || product;
    if (zonderVoorraad) return { product: product, variant: variant };
    if ((bron.availability && bron.availability.sold_out) || bron.is_available === false) return null;
    return { product: product, variant: variant };
  }

  /** Zin in de melding onder de knop, met optioneel "Andere dag" en een link naar de webshop. */
  function zeg(zin, dag) {
    if (!melding) return;
    melding.textContent = '';
    setTimeout(function () {
      melding.appendChild(document.createTextNode(zin));
      if (!dag) return;
      var ander = document.createElement('button');
      ander.type = 'button';
      ander.className = 'wp-link';
      ander.textContent = gettext('Andere dag');
      ander.onclick = function () {
        // Nog niet in het mandje (op die dag niet te bestellen): andere dag en dan erin.
        // Wel erin: alleen de dag van het mandje wisselen.
        if (dag.basis) kiesDag(dag.productId, dag.naam, true).then(function (d) { if (d) opDag(dag.basis, d, dag.link); });
        else kiesDag(dag.productId, dag.naam, false).then(meldDag);
      };
      melding.appendChild(document.createTextNode(' '));
      melding.appendChild(ander);
      if (dag.date) {
        var verder = document.createElement('a');
        verder.className = 'wp-link';
        verder.href = '/assortiment/?date=' + encodeURIComponent(dag.date) +
          '&location=' + encodeURIComponent(dag.location);
        verder.textContent = gettext('Verder winkelen voor die dag');
        melding.appendChild(document.createTextNode(' '));
        melding.appendChild(verder);
      }
    }, 50);
  }

  function leesDag() {
    try { return JSON.parse(localStorage.getItem('checkout_preselect') || 'null'); } catch (e) { return null; }
  }

  /** Bewaar dag en afhaalpunt zoals de datumbalk (date-picker.js) dat doet, voor de checkout. */
  function bewaarDag(keuze) {
    try {
      localStorage.setItem('checkout_preselect', JSON.stringify({
        date: keuze.date, location: keuze.location, fulfilment: 'pickup'
      }));
    } catch (e) { /* zonder opslag kiest de checkout de dag zelf */ }
  }

  /** Venster open; na een keuze bewaard. Belofte met de keuze (+ productId en naam) of null. */
  function kiesDag(id, naam, erbij) {
    return WinkelDagvenster.open({ productId: id, naam: naam, terug: knop.getAttribute('href'), erbij: erbij })
      .then(function (keuze) {
        if (!keuze) return null;
        bewaarDag(keuze);
        keuze.productId = id;
        keuze.naam = naam;
        return keuze;
      });
  }

  function meldDag(keuze) {
    if (!keuze) return;
    zeg(zin(gettext('Ophalen op %(dag)s bij %(plek)s.'),
      { dag: WinkelDagvenster.dagTekst(keuze.date), plek: keuze.plek }), keuze);
  }

  function erin(keuze) {
    var item = MandjeToevoegen.regel(keuze.product, keuze.variant, 1, [], null, 0);
    if (MandjeToevoegen.zet(item, 1) !== 'erin') return null;
    MandjeToevoegen.laatZien(1, item.name, null);
    return item;
  }

  /** Vers brood: eerst dag en afhaalpunt (of de eerder gekozen dag), dan met de beschikbaarheid van die dag erin. */
  function metDagErin(basis, link) {
    var id = basis.variant ? basis.variant.id : basis.product.id;
    var naam = basis.product.name + (basis.variant ? ' (' + basis.variant.variant_name + ')' : '');
    WinkelDagvenster.nogGeldig(id, leesDag()).then(function (eerder) {
      if (!eerder) return kiesDag(id, naam, true);
      eerder.productId = id;
      eerder.naam = naam;
      return eerder;
    }).then(function (dag) {
      if (dag) opDag(basis, dag, link);
    });
  }

  /**
   * Zet de deur op ophalen (shop/services/deur.py), zoals de route via de deur Brood dat doet.
   * Zonder deur opent de checkout bij een winkel met post zonder dag op Bezorgen, terwijl dit
   * brood alleen opgehaald kan worden. De redirect volgen we niet; de sessie is dan al gezet.
   */
  var deurOphalen = null;
  function zetDeurOphalen() {
    var url = knop.getAttribute('data-deur-ophalen');
    if (!url) return Promise.resolve();
    if (!deurOphalen) {
      deurOphalen = fetch(url, { credentials: 'same-origin', redirect: 'manual' })
        .catch(function () { deurOphalen = null; });
    }
    return deurOphalen;
  }

  /** Met de catalogus van *dag* (prijs en voorraad van die dag) erin, of zeggen dat het die dag niet kan. */
  function opDag(basis, dag, link) {
    Promise.all([haal('/api/products/?date=' + encodeURIComponent(dag.date)), zetDeurOphalen()]).then(function (r) {
      var lijst = r[0];
      var keuze = kies(lijst);
      var dagNaam = WinkelDagvenster.dagTekst(dag.date);
      if (!keuze) {
        zeg(zin(gettext('Op %(dag)s is %(naam)s niet te bestellen. Kies een andere dag.'),
          { dag: dagNaam, naam: dag.naam }),
          { productId: dag.productId, naam: dag.naam, basis: basis, link: link });
        return;
      }
      if (!erin(keuze)) { window.location.href = link; return; }
      zeg(zin(gettext('%(naam)s zit in je mandje voor %(dag)s, ophalen bij %(plek)s.'),
        { naam: dag.naam, dag: dagNaam, plek: dag.plek }), dag);
    });
  }

  knop.addEventListener('click', function (e) {
    e.preventDefault();
    var link = knop.getAttribute('href');
    laad().then(function (producten) {
      var keuze = kies(producten, metDag);
      if (!keuze) {
        window.location.href = link;
        return;
      }
      // Een workshop mengt niet met de rest (boeking-los.js); die keuze en uitleg staan in
      // het assortiment, dus daar heen in plaats van stil niets te doen.
      if (window.BoekingLos) {
        var mandje = [];
        try { mandje = JSON.parse(localStorage.getItem('cart') || '[]'); } catch (fout) { mandje = []; }
        var proef = MandjeToevoegen.regel(keuze.product, keuze.variant, 1, [], null, 0);
        if (BoekingLos.mengt(mandje, proef)) {
          window.location.href = link;
          return;
        }
      }
      if (metDag) { metDagErin(keuze, link); return; }
      var item = erin(keuze);
      if (!item) { window.location.href = link; return; }
      zeg(zin(gettext('%(naam)s zit in je mandje.'), { naam: item.name }));
    });
  });

  // Alvast ophalen zodra de pagina rustig is, zodat de klik direct werkt.
  window.addEventListener('load', function () { setTimeout(laad, 300); });
})();
