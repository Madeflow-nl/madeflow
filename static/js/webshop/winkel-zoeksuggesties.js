/**
 * Zoekbalk in de kop van het website-thema (docs/features/winkelweergave.md, "Zoeken vanuit
 * de kop"). Een losse suggestielijst bovenop window.WinkelZoeker, zonder Alpine: de
 * themapagina's hebben geen winkelcomponent.
 *
 * - De catalogus (/api/products/ en /api/categories/) wordt pas bij de eerste focus gehaald.
 * - Leeg veld: de categorieën als snelknoppen. Tikfout: "Bedoel je ...?". Niets: een link naar
 *   het hele assortiment.
 * - Pijltjes, Enter, Esc en "/" als sneltoets. Enter zonder keuze verstuurt het formulier, dat
 *   ook zonder JS werkt: /assortiment/?browse=1&zoek=...
 *
 * Alle tekst gaat via textContent; niets uit de zoekterm of de catalogus komt als HTML op de
 * pagina. Safari 14 baseline: geen optional chaining, geen nullish coalescing.
 */
(function () {
  'use strict';

  var MAX_REGELS = 8;
  // Teksten via de JS-catalogus van de pagina (46T027); zonder catalogus NL.
  var gettext = window.django && typeof django.gettext === 'function'
    ? django.gettext : function (t) { return t; };

  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  function euro(bedrag) {
    var n = Number(bedrag);
    if (bedrag === null || bedrag === undefined || bedrag === '' || isNaN(n)) return '';
    var vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(n));
    if (vreemd) return vreemd;
    return '€ ' + n.toFixed(2).replace('.', ',');
  }

  // Wat de lijst toont voor een zoekterm: puur, zodat het los te testen is.
  function regels(producten, categorieen, q, groepen) {
    var zoeker = window.WinkelZoeker;
    var term = String(q || '').trim();
    if (!term) {
      return { soort: 'leeg', snel: (categorieen || []).slice(0, 6), items: [], bedoeld: '' };
    }
    if (term.replace(/\s/g, '').length < zoeker.MIN_TEKENS) {
      return { soort: 'kort', snel: [], items: [], bedoeld: '' };
    }
    var tabs = (categorieen || []).map(function (c) { return { id: c.id, name: c.name }; });
    var r = zoeker.zoek(producten || [], tabs, term, groepen || [], document.documentElement.lang);
    if (!r.prods.length) return { soort: 'niets', snel: [], items: [], bedoeld: '' };
    return { soort: 'treffers', snel: [], items: r.prods.slice(0, MAX_REGELS), bedoeld: r.bedoeld };
  }

  // Naam in drie stukken rond het eerste zoekwoord, voor een <mark> zonder innerHTML.
  function markeerDelen(naam, q) {
    var tekst = String(naam || '');
    var t = String(q || '').trim().toLowerCase().split(/\s+/)[0];
    var i = t ? tekst.toLowerCase().indexOf(t) : -1;
    if (i < 0) return [tekst, '', ''];
    return [tekst.slice(0, i), tekst.slice(i, i + t.length), tekst.slice(i + t.length)];
  }

  function el(tag, klas, tekst) {
    var e = document.createElement(tag);
    if (klas) e.className = klas;
    if (tekst !== undefined) e.textContent = tekst;
    return e;
  }

  function leesSynoniemen() {
    var bron = document.getElementById('winkel-synoniemen');
    if (!bron) return [];
    try {
      var data = JSON.parse(bron.textContent);
      return Array.isArray(data) ? data : [];
    } catch (e) {
      return [];
    }
  }

  function koppel(form) {
    var invoer = form.querySelector('input[name="zoek"]');
    var lijst = form.querySelector('[data-zoek-lijst]');
    if (!invoer || !lijst || !window.fetch || !window.WinkelZoeker) return;

    var assortiment = form.getAttribute('action') || '/assortiment/';
    var producten = null;
    var categorieen = [];
    var groepen = leesSynoniemen();
    var laden = null;
    var actief = -1;
    // Op de telefoon knipt de kop alles wat eronder uitsteekt af (thema.css, het menu dat
    // ernaast klaarstaat). Zolang de lijst open is, mag hij eruit hangen.
    var kop = form.closest ? form.closest('.site-header') : null;

    function haalCatalogus() {
      if (laden) return laden;
      var opties = { credentials: 'same-origin', headers: { Accept: 'application/json' } };
      laden = Promise.all([
        window.fetch(form.getAttribute('data-producten'), opties).then(function (r) { return r.ok ? r.json() : []; }),
        window.fetch(form.getAttribute('data-categorieen'), opties).then(function (r) { return r.ok ? r.json() : []; })
      ]).then(function (data) {
        producten = Array.isArray(data[0]) ? data[0] : [];
        // /api/categories/ geeft { categories: [...], alles_order }.
        categorieen = (data[1] && data[1].categories) || [];
      }, function () {
        producten = [];
      });
      return laden;
    }

    function sluit() {
      lijst.hidden = true;
      if (kop) kop.classList.remove('zoek-open');
      invoer.setAttribute('aria-expanded', 'false');
      invoer.removeAttribute('aria-activedescendant');
      actief = -1;
    }

    function open() {
      lijst.hidden = false;
      if (kop) kop.classList.add('zoek-open');
      invoer.setAttribute('aria-expanded', 'true');
    }

    function productRegel(p, i, q) {
      var a = el('a', 'zoek-optie');
      a.id = 'zoek-optie-' + i;
      a.setAttribute('role', 'option');
      a.setAttribute('aria-selected', 'false');
      a.href = assortiment + '?product=' + encodeURIComponent(p.id);
      var foto = p.image_small || p.image;
      if (foto) {
        var img = el('img', 'zoek-optie__foto');
        img.src = foto;
        img.alt = '';
        img.loading = 'lazy';
        a.appendChild(img);
      } else {
        a.appendChild(el('span', 'zoek-optie__foto zoek-optie__foto--leeg'));
      }
      var tekst = el('span', 'zoek-optie__tekst');
      var naam = el('b');
      var delen = markeerDelen(p.name, q);
      naam.appendChild(document.createTextNode(delen[0]));
      if (delen[1]) naam.appendChild(el('mark', '', delen[1]));
      naam.appendChild(document.createTextNode(delen[2]));
      tekst.appendChild(naam);
      var cat = (p.categories && p.categories[0] && p.categories[0].name) || '';
      if (cat) tekst.appendChild(el('small', '', cat));
      a.appendChild(tekst);
      var prijs = euro(p.price);
      a.appendChild(el('span', prijs ? 'zoek-optie__prijs' : 'zoek-optie__prijs zoek-optie__prijs--volgt', prijs || gettext('prijs volgt')));
      return a;
    }

    function teken() {
      var q = invoer.value;
      var r = regels(producten || [], categorieen, q, groepen);
      lijst.textContent = '';
      actief = -1;
      if (r.soort === 'kort') return sluit();
      if (r.soort === 'leeg') {
        if (!r.snel.length) return sluit();
        lijst.appendChild(el('div', 'zoek-lijst__kop', gettext('Waar ben je naar op zoek?')));
        var snel = el('div', 'zoek-lijst__snel');
        r.snel.forEach(function (c) {
          var knop = el('a', 'zoek-snel', c.name);
          knop.href = assortiment + '?browse=1&categorie=' + encodeURIComponent(c.slug || '');
          snel.appendChild(knop);
        });
        lijst.appendChild(snel);
        return open();
      }
      if (r.soort === 'niets') {
        var niets = el('div', 'zoek-lijst__niets');
        niets.appendChild(document.createTextNode(zin(
          gettext('Ik vind niets voor "%(zoekterm)s". Misschien heet het hier anders.'),
          { zoekterm: q.trim() }
        ) + ' '));
        var alles = el('a', '', gettext('Bekijk het hele assortiment'));
        alles.href = assortiment + '?browse=1';
        niets.appendChild(alles);
        lijst.appendChild(niets);
        return open();
      }
      if (r.bedoeld) {
        // Hele zin met het woord vet ertussen; de delen rond %(woord)s komen uit de vertaling.
        var delen = gettext('Bedoel je %(woord)s?').split('%(woord)s');
        var bedoel = el('div', 'zoek-lijst__bedoel', delen[0]);
        bedoel.appendChild(el('b', '', r.bedoeld.toLowerCase()));
        bedoel.appendChild(document.createTextNode(delen.slice(1).join('')));
        lijst.appendChild(bedoel);
      }
      r.items.forEach(function (p, i) { lijst.appendChild(productRegel(p, i, q)); });
      open();
    }

    function kies(stap) {
      var opties = lijst.querySelectorAll('.zoek-optie');
      if (!opties.length) return;
      if (actief >= 0) opties[actief].setAttribute('aria-selected', 'false');
      actief = (actief + stap + opties.length) % opties.length;
      opties[actief].setAttribute('aria-selected', 'true');
      invoer.setAttribute('aria-activedescendant', opties[actief].id);
      if (opties[actief].scrollIntoView) opties[actief].scrollIntoView({ block: 'nearest' });
    }

    invoer.addEventListener('focus', function () { haalCatalogus().then(teken); });
    invoer.addEventListener('input', function () {
      if (producten === null) haalCatalogus().then(teken);
      else teken();
    });
    invoer.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); kies(1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); kies(-1); }
      else if (e.key === 'Escape') { sluit(); }
      else if (e.key === 'Enter' && actief >= 0) {
        e.preventDefault();
        lijst.querySelectorAll('.zoek-optie')[actief].click();
      }
    });
    document.addEventListener('click', function (e) {
      if (!form.contains(e.target)) sluit();
    });
    document.addEventListener('keydown', function (e) {
      var tag = document.activeElement && document.activeElement.tagName;
      if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(tag || '')) {
        e.preventDefault();
        invoer.focus();
      }
    });
  }

  window.WinkelZoeksuggesties = { regels: regels, markeerDelen: markeerDelen, euro: euro, koppel: koppel };

  var formulieren = document.querySelectorAll('[data-winkel-zoek]');
  for (var i = 0; i < formulieren.length; i++) koppel(formulieren[i]);
})();
