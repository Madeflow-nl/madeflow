/**
 * Dagvenster op de productpagina: afhaalpunt en dag kiezen zonder de pagina te verlaten.
 *
 * Vers brood met "Eerst de dag vragen" (docs/features/winkelpaginas.md, "Op het bestel-domein").
 * Per afhaalpunt de eerstvolgende dagen; "Andere dag kiezen" opent een maandkalender met
 * dezelfde dagen als de webshop tot ver vooruit. De dagen komen uit `/api/available-dates/`
 * met het mandje plus dit brood erbij, dus gesloten dagen, dagen waarop iets uit het mandje
 * niet kan en volle dagen (vol_voor_mandje) zijn niet te kiezen. De checkout toetst opnieuw.
 *
 * Teksten uit de API (namen, adressen) gaan altijd via textContent, nooit als HTML.
 *
 * Paginataal (46T022): vaste teksten uit de JS-catalogus als hele zinnen; datums, maandkop en
 * weekdagen via Intl. Zonder catalogus of in NL woordelijk de vaste Nederlandse tekst.
 *
 * Safari 14 / iOS 14 baseline: var/function, geen `?.`, `??`.
 */
(function () {
  'use strict';

  var EERSTE = 4;  // zoveel dagen per afhaalpunt direct zichtbaar
  var DAGEN = ['zondag', 'maandag', 'dinsdag', 'woensdag', 'donderdag', 'vrijdag', 'zaterdag'];
  var MAANDEN = ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus',
    'september', 'oktober', 'november', 'december'];

  var plekken = null;  // belofte: de afhaalpunten

  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (t) { return t; };
  var pgettext = typeof dj.pgettext === 'function' ? dj.pgettext : function (c, t) { return t; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  /** Datum in de paginataal via Intl; '' in NL, zonder Intl of bij een fout (NL-terugval). */
  function inTaal(d, opties) {
    var taal = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    if (taal.indexOf('nl') === 0 || !window.Intl) return '';
    try { return d.toLocaleDateString(taal === 'en' ? 'en-GB' : taal, opties); } catch (e) { return ''; }
  }

  function datum(str) {
    var d = String(str).split('-');
    return new Date(+d[0], +d[1] - 1, +d[2]);
  }

  function dagTekst(str) {
    var d = datum(str);
    return inTaal(d, { weekday: 'long', day: 'numeric', month: 'long' }) ||
      DAGEN[d.getDay()] + ' ' + d.getDate() + ' ' + MAANDEN[d.getMonth()];
  }

  function dagKort(str) {
    var d = datum(str);
    return inTaal(d, { weekday: 'short', day: 'numeric', month: 'short' }) ||
      DAGEN[d.getDay()].slice(0, 2) + ' ' + d.getDate() + ' ' + MAANDEN[d.getMonth()].slice(0, 3);
  }

  /** Weekdagkop van de kalender, maandag eerst (1 januari 2024 is een maandag). */
  function weekdagen() {
    return ['ma', 'di', 'wo', 'do', 'vr', 'za', 'zo'].map(function (w, i) {
      return inTaal(new Date(2024, 0, 1 + i), { weekday: 'short' }) || w;
    });
  }

  /** Maandkop: in een andere taal met hoofdletter ("June 2030"), NL ongewijzigd. */
  function maandKop(maand, jaar) {
    var vreemd = inTaal(new Date(jaar, maand, 1), { month: 'long', year: 'numeric' });
    return vreemd ? vreemd.charAt(0).toUpperCase() + vreemd.slice(1) : MAANDEN[maand] + ' ' + jaar;
  }

  function json(url) {
    return fetch(url, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error('status ' + r.status);
      return r.json();
    });
  }

  function laadPlekken() {
    if (!plekken) {
      plekken = json('/api/pickup-locations/').catch(function () { plekken = null; return []; });
    }
    return plekken;
  }

  /** Mandje plus dit product (+1 als *erbij*), als products- en aantallen-parameters. */
  function mandParams(productId, erbij) {
    var totalen = window.CartAvailability ? CartAvailability.cartTotalsPerProduct() : [];
    var ids = [];
    var paren = [];
    var gezien = false;
    for (var i = 0; i < totalen.length; i++) {
      var t = totalen[i];
      var n = t.quantity;
      if (t.product_id === productId) { gezien = true; if (erbij) n += 1; }
      ids.push(t.product_id);
      if (n > 0) paren.push(t.product_id + ':' + n);
    }
    if (!gezien) { ids.push(productId); if (erbij) paren.push(productId + ':1'); }
    return '&products=' + encodeURIComponent(ids.join(',')) +
      (paren.length ? '&aantallen=' + encodeURIComponent(paren.join(',')) : '');
  }

  /** Kiesbare dagen en gesloten dagen voor één afhaalpunt (volle dagen eruit). */
  function laadDagen(plekId, productId, erbij) {
    var url = '/api/available-dates/?with_closed=1&location=' + encodeURIComponent(plekId) +
      mandParams(productId, erbij);
    return json(url).then(function (data) {
      // Een dag waarop het mandje niet past, is hier nooit te kiezen: dit venster heeft geen
      // kaart die uitlegt wat er dan af gaat (het assortiment wel, cart-availability.js).
      var vol = {};
      (data.vol_voor_mandje || []).forEach(function (d) { vol[d] = true; });
      var dicht = (data.closed_dates || []).slice();
      var dagen = [];
      (data.available_dates || []).forEach(function (x) {
        var d = typeof x === 'string' ? x : x.date;
        if (vol[d]) dicht.push({ date: d, reason: pgettext('dag', 'Vol') });
        else dagen.push(d);
      });
      return { dagen: dagen, dicht: dicht };
    }).catch(function () { return { dagen: [], dicht: [] }; });
  }

  function el(tag, klasse, tekst) {
    var e = document.createElement(tag);
    if (klasse) e.className = klasse;
    if (tekst != null) e.textContent = tekst;
    return e;
  }

  function knopje(klasse, tekst) {
    var b = el('button', klasse, tekst);
    b.type = 'button';
    return b;
  }

  /** De maandkalender van één afhaalpunt; *kies(dag)* bij een klik op een open dag. */
  function kalender(dagen, dicht, kies) {
    var doos = el('div', 'wp-dv__kal');
    var eerste = datum(dagen[0]);
    var laatste = datum(dagen[dagen.length - 1]);
    var jaar = eerste.getFullYear();
    var maand = eerste.getMonth();

    function teken() {
      doos.textContent = '';
      var kop = el('div', 'wp-dv__kalkop');
      var terug = knopje('wp-dv__nav', '‹');
      var verder = knopje('wp-dv__nav', '›');
      terug.setAttribute('aria-label', gettext('Vorige maand'));
      verder.setAttribute('aria-label', gettext('Volgende maand'));
      terug.disabled = jaar * 12 + maand <= eerste.getFullYear() * 12 + eerste.getMonth();
      verder.disabled = jaar * 12 + maand >= laatste.getFullYear() * 12 + laatste.getMonth();
      terug.onclick = function () { maand -= 1; if (maand < 0) { maand = 11; jaar -= 1; } teken(); };
      verder.onclick = function () { maand += 1; if (maand > 11) { maand = 0; jaar += 1; } teken(); };
      kop.appendChild(terug);
      kop.appendChild(el('span', 'wp-dv__maand', maandKop(maand, jaar)));
      kop.appendChild(verder);
      doos.appendChild(kop);
      var rooster = el('div', 'wp-dv__rooster');
      weekdagen().forEach(function (w) {
        rooster.appendChild(el('span', 'wp-dv__wd', w));
      });
      CalendarUtils.buildCalendarMonth(jaar, maand, dagen, '', dicht).forEach(function (d) {
        if (d.empty) { rooster.appendChild(el('span', 'wp-dv__leeg')); return; }
        var b = knopje('wp-dv__kdag', String(d.day));
        if (d.isAvailable) {
          b.classList.add('is-open');
          b.setAttribute('aria-label', dagTekst(d.dateStr));
          b.onclick = function () { kies(d.dateStr); };
        } else {
          b.disabled = true;
          if (d.isClosed && d.closedReason) b.title = d.closedReason;
        }
        rooster.appendChild(b);
      });
      doos.appendChild(rooster);
    }
    teken();
    return doos;
  }

  /** Eén afhaalpunt: naam, adres, de eerstvolgende dagen en "Andere dag kiezen". */
  function plekBlok(plek, info, kies) {
    var blok = el('section', 'wp-dv__plek');
    blok.appendChild(el('b', 'wp-dv__naam', plek.name));
    if (plek.address) blok.appendChild(el('span', 'wp-dv__adres', plek.address));
    if (!info.dagen.length) {
      blok.appendChild(el('p', 'wp-dv__geen', gettext('Hier is de komende tijd geen dag te kiezen.')));
      return blok;
    }
    var rij = el('div', 'wp-dv__dagen');
    info.dagen.slice(0, EERSTE).forEach(function (dag) {
      var b = knopje('wp-dv__dag', dagKort(dag));
      b.setAttribute('aria-label', dagTekst(dag) + ', ' + plek.name);
      b.onclick = function () { kies(dag); };
      rij.appendChild(b);
    });
    blok.appendChild(rij);
    if (info.dagen.length > EERSTE) {
      var ander = knopje('wp-dv__ander', gettext('Andere dag kiezen'));
      ander.setAttribute('aria-expanded', 'false');
      var kal = null;
      ander.onclick = function () {
        if (!kal) { kal = kalender(info.dagen, info.dicht, kies); blok.appendChild(kal); }
        else kal.hidden = !kal.hidden;
        ander.setAttribute('aria-expanded', kal.hidden ? 'false' : 'true');
      };
      blok.appendChild(ander);
    }
    return blok;
  }

  /**
   * Open het venster. Belofte met {date, location, plek} na een keuze, of null als de
   * klant het sluit. *opties*: productId (zak of product), naam, terug (link als niets kan),
   * erbij (true = het brood komt er nog bij; false = alleen de dag wisselen).
   */
  function open(opties) {
    return new Promise(function (klaar) {
      var vorige = document.activeElement;
      var laag = el('div', 'wp-dv');
      var achter = el('div', 'wp-dv__achter');
      var doos = el('div', 'wp-dv__doos');
      doos.setAttribute('role', 'dialog');
      doos.setAttribute('aria-modal', 'true');
      doos.setAttribute('aria-labelledby', 'wp-dv-kop');
      var dicht = knopje('wp-dv__dicht', '×');
      dicht.setAttribute('aria-label', gettext('Sluiten'));
      var kop = el('h2', '', gettext('Waar en wanneer haal je op?'));
      kop.id = 'wp-dv-kop';
      var sub = el('p', 'wp-dv__sub', opties.erbij === false
        ? gettext('Kies een plek en een dag. Die gelden voor je hele mandje.')
        : zin(gettext('Vers brood bakken we op bestelling. Kies een plek en een dag, dan gaat %(naam)s meteen in je mandje.'),
          { naam: opties.naam }));
      var lijst = el('div', 'wp-dv__lijst', gettext('Even de dagen ophalen…'));
      lijst.setAttribute('aria-live', 'polite');
      doos.appendChild(dicht);
      doos.appendChild(kop);
      doos.appendChild(sub);
      doos.appendChild(lijst);
      laag.appendChild(achter);
      laag.appendChild(doos);
      document.body.appendChild(laag);
      var oudOverflow = document.documentElement.style.overflow;
      document.documentElement.style.overflow = 'hidden';
      dicht.focus();

      var klaarGemeld = false;
      function sluit(keuze) {
        if (klaarGemeld) return;
        klaarGemeld = true;
        document.removeEventListener('keydown', toets, true);
        document.documentElement.style.overflow = oudOverflow;
        if (laag.parentNode) laag.parentNode.removeChild(laag);
        if (vorige && vorige.focus) vorige.focus();
        klaar(keuze);
      }
      function toets(e) {
        if (e.key === 'Escape') { e.preventDefault(); sluit(null); return; }
        if (e.key !== 'Tab') return;
        var focusbaar = doos.querySelectorAll('button:not([disabled]), a[href]');
        if (!focusbaar.length) return;
        var eerste = focusbaar[0];
        var laatste = focusbaar[focusbaar.length - 1];
        if (e.shiftKey && document.activeElement === eerste) { e.preventDefault(); laatste.focus(); }
        else if (!e.shiftKey && document.activeElement === laatste) { e.preventDefault(); eerste.focus(); }
      }
      document.addEventListener('keydown', toets, true);
      achter.onclick = function () { sluit(null); };
      dicht.onclick = function () { sluit(null); };

      laadPlekken().then(function (lijstPlekken) {
        return Promise.all(lijstPlekken.map(function (p) {
          return laadDagen(p.id, opties.productId, opties.erbij !== false).then(function (info) {
            return { plek: p, info: info };
          });
        }));
      }).then(function (rijen) {
        if (klaarGemeld) return;
        lijst.textContent = '';
        var iets = false;
        rijen.forEach(function (r) {
          if (r.info.dagen.length) iets = true;
          lijst.appendChild(plekBlok(r.plek, r.info, function (dag) {
            sluit({ date: dag, location: String(r.plek.id), plek: r.plek.name });
          }));
        });
        if (!iets) {
          lijst.textContent = '';
          lijst.appendChild(el('p', 'wp-dv__geen',
            gettext('Er is nu geen afhaaldag waarop alles uit je mandje kan.')));
          if (opties.terug) {
            var a = el('a', 'wp-dv__ander', gettext('Kies je dag in de webshop'));
            a.href = opties.terug;
            lijst.appendChild(a);
          }
        }
      });
    });
  }

  /** Geldt een eerder gekozen dag en afhaalpunt nog voor dit brood? {date, location, plek} of null. */
  function nogGeldig(productId, keuze) {
    if (!keuze || !keuze.date || !keuze.location) return Promise.resolve(null);
    return laadPlekken().then(function (lijstPlekken) {
      var plek = null;
      for (var i = 0; i < lijstPlekken.length; i++) {
        if (String(lijstPlekken[i].id) === String(keuze.location)) plek = lijstPlekken[i];
      }
      if (!plek) return null;
      return laadDagen(plek.id, productId, true).then(function (info) {
        if (info.dagen.indexOf(keuze.date) < 0) return null;
        return { date: keuze.date, location: String(plek.id), plek: plek.name };
      });
    });
  }

  window.WinkelDagvenster = { open: open, nogGeldig: nogGeldig, dagTekst: dagTekst };
})();
