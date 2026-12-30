/**
 * Verzending in de mand op de productpagina bij post (docs/features/verzenden-per-post.md).
 *
 * Alleen geladen als deze klant per post bestelt (geen dag kiezen). Vraagt bij elke
 * mandwijziging de verzending op bij POST /api/verzendquote/ (debounce 300 ms, een
 * ouder antwoord wordt genegeerd) en zet de uitkomst in `$store.verzending`; de
 * mand-templates tonen alleen wat de store zegt. De browser rekent geen soort of prijs.
 *
 * Safari 14 / iOS 14 baseline: var, function, geen moderne API's.
 */
(function () {
  'use strict';

  var QUOTE_URL = '/api/verzendquote/';
  var nr = 0;
  var timer = null;

  // Teksten in de paginataal (49T002): hele zinnen per verpakking, het bedrag als benoemde
  // placeholder. Zonder catalogus blijft alles woordelijk NL. Delen van de korte balkregel
  // staan met " · " naast elkaar; elk deel is zelf een hele zin.
  var dj = window.django || {};
  var gettext = typeof dj.gettext === 'function' ? dj.gettext : function (s) { return s; };
  function zin(fmt, waarden) {
    return fmt.replace(/%\((\w+)\)s/g, function (_, k) { return waarden[k]; });
  }

  function euro(bedrag) {
    var vreemd = (window.WinkelBedrag && window.WinkelBedrag.vreemd(bedrag));
    if (vreemd) return vreemd;
    return new Intl.NumberFormat('nl-NL', { style: 'currency', currency: 'EUR' }).format(bedrag);
  }

  function leesMand() {
    try {
      return JSON.parse(window.localStorage.getItem('cart') || '[]');
    } catch (e) {
      return [];
    }
  }

  /** "Per post als brievenbuspakje: € 3,95" uit een quote-antwoord. */
  function zinVoor(q) {
    if (q && q.digitaal) return gettext('Gratis download, per mail');
    if (!q || !q.soort) return '';
    var bedrag = euro(parseFloat(q.prijs) || 0);
    if (q.soort === 'brievenbuspakje') {
      return q.gratis
        ? gettext('Per post als brievenbuspakje: gratis')
        : zin(gettext('Per post als brievenbuspakje: %(bedrag)s'), { bedrag: bedrag });
    }
    if (q.soort === 'pakket') {
      if (q.gratis) return gettext('Per post als pakket: gratis');
      // Meer pakketten op gewicht: aantal en bedragen komen van de server.
      if (q.pakketten > 1 && q.prijs_per_pakket !== null && q.prijs_per_pakket !== undefined) {
        return zin(gettext('Per post in %(aantal)s pakketten: %(aantal)s × %(per_pakket)s = %(bedrag)s'), {
          aantal: String(q.pakketten),
          per_pakket: euro(parseFloat(q.prijs_per_pakket) || 0),
          bedrag: bedrag
        });
      }
      return zin(gettext('Per post als pakket: %(bedrag)s'), { bedrag: bedrag });
    }
    // Onbekende soort van de server: letterlijk, zoals voorheen.
    return 'Per post als ' + q.soort + ': ' + (q.gratis ? 'gratis' : bedrag);
  }

  /**
   * Korte regel voor de mandjesbalk op de telefoon (winkelweergave,
   * docs/features/winkelweergave.md): "Pakket € 8,95 · ophalen is gratis",
   * met drempel "Brievenbuspakje € 4,25 · nog € 12,30 tot gratis".
   */
  function kortVoor(q, ophalenKan) {
    if (q && q.digitaal) return gettext('Gratis download');
    if (!q || !q.soort) return '';
    if (q.gratis) return gettext('Je krijgt gratis verzending');
    var bedrag = { bedrag: euro(parseFloat(q.prijs) || 0) };
    var prijs = q.soort === 'brievenbuspakje'
      ? zin(gettext('Brievenbuspakje %(bedrag)s'), bedrag)
      : q.pakketten > 1
        ? zin(gettext('%(aantal)s pakketten %(bedrag)s'), { aantal: String(q.pakketten), bedrag: bedrag.bedrag })
        : zin(gettext('Pakket %(bedrag)s'), bedrag);
    var nog = parseFloat(q.nog_tot_gratis);
    if (nog > 0) return prijs + ' \u00b7 ' + zin(gettext('nog %(bedrag)s tot gratis'), { bedrag: euro(nog) });
    return ophalenKan ? prijs + ' \u00b7 ' + gettext('ophalen is gratis') : prijs;
  }

  function zet(store, q, fout) {
    store.zin = fout ? '' : zinVoor(q);
    store.reden = fout || !q ? '' : (q.reden || '');
    store.fout = !!fout;
    store.quote = fout ? null : (q || null);
  }

  function haal(store) {
    var mand = leesMand();
    var eigen = ++nr;
    if (!mand.length) {
      zet(store, null, false);
      return;
    }
    // Recepten (pdf per mail) gaan niet mee in de verzending.
    var fysiek = mand.filter(function (item) { return !item.is_digitaal; });
    if (!fysiek.length) {
      zet(store, { digitaal: true }, false);
      return;
    }
    var lines = fysiek.map(function (item) {
      return { product_id: item.product_id, quantity: item.quantity };
    });
    fetch(QUOTE_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lines: lines, fulfilment_type: 'delivery' })
    }).then(function (res) {
      if (!res.ok) throw new Error('quote ' + res.status);
      return res.json();
    }).then(function (q) {
      if (eigen === nr) zet(store, q, false);
    }).catch(function () {
      if (eigen === nr) zet(store, null, true);
    });
  }

  function vraag(store) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(function () { haal(store); }, 300);
  }

  function start() {
    window.Alpine.store('verzending', {
      zin: '',
      reden: '',
      fout: false,
      quote: null,
      kort: function (ophalenKan) { return kortVoor(this.quote, ophalenKan); }
    });
    var store = window.Alpine.store('verzending');
    window.addEventListener('cart-updated', function () { vraag(store); });
    vraag(store);
  }

  if (window.Alpine && window.Alpine.store) {
    start();
  } else {
    document.addEventListener('alpine:init', start);
  }

  window.MandVerzending = { zinVoor: zinVoor, kortVoor: kortVoor };
})();
