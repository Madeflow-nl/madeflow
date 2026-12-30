/**
 * Bedragen in backoffice-scripts (NL-23a), alleen voor weergave.
 *
 * BoBedrag.bedrag(waarde) geeft letterlijk dezelfde tekst als het templatefilter `bedrag`
 * (core/templatetags/core_tags.py, `_BEDRAG_VORM`): NL "€ 1.128,55", EN "€1,128.55",
 * DE "1.128,55 €", FR "1 128,55 €" (DE en FR met harde spaties, \u00a0, zoals het filter; NL
 * een gewone spatie na het euroteken); het minteken vooraan; leeg bij een ongeldige waarde.
 * Bewust zonder Intl, zodat browser en server nooit verschillen. Afronden gebeurt half omhoog
 * op de decimale schrijfwijze (zoals Decimal in het filter), niet met toFixed.
 * De vier regels in VORM zijn gelijk aan `_BEDRAG_VORM`; core/tests_template_bedrag.py leest ze
 * hier uit en tests-browser/unit/bo-bedrag.spec.js deelt de tabel met het filter.
 * Rekenwaarden blijven getallen: gebruik de uitkomst nooit als invoer of om mee te rekenen.
 */
(function () {
  'use strict';

  var VORM = {
    nl: { duizend: '.', komma: ',', voor: '€ ', na: '' },
    en: { duizend: ',', komma: '.', voor: '€', na: '' },
    de: { duizend: '.', komma: ',', voor: '', na: '\u00a0€' },
    fr: { duizend: '\u00a0', komma: ',', voor: '', na: '\u00a0€' },
  };
  var GETAL = /^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?$/;

  /** Taal van de pagina (<html lang>), eerste twee letters. */
  function taal() {
    var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    return lang.slice(0, 2);
  }

  function nullen(aantal) {
    return new Array(aantal + 1).join('0');
  }

  /** Cijfers van het bedrag in centen, half omhoog afgerond; null bij een ongeldige waarde. */
  function centen(waarde) {
    var tekst;
    if (typeof waarde === 'number') {
      if (!isFinite(waarde)) return null;
      tekst = String(waarde);
    } else if (typeof waarde === 'string') {
      tekst = waarde.trim();
    } else {
      return null;
    }
    var deel = GETAL.exec(tekst);
    if (!deel || (!deel[2] && !deel[3])) return null;
    var heel = deel[2] || '';
    var rest = deel[3] || '';
    var macht = parseInt(deel[4] || '0', 10);
    if (Math.abs(macht) > 60) return null;
    if (macht > 0) {
      rest += nullen(macht);
      heel += rest.slice(0, macht);
      rest = rest.slice(macht);
    } else if (macht < 0) {
      heel = nullen(-macht) + heel;
      rest = heel.slice(macht) + rest;
      heel = heel.slice(0, macht);
    }
    var cijfers = (heel + (rest + '00').slice(0, 2)).split('');
    if (rest.charAt(2) >= '5') {
      var i = cijfers.length - 1;
      while (i >= 0 && cijfers[i] === '9') cijfers[i--] = '0';
      if (i >= 0) cijfers[i] = String(Number(cijfers[i]) + 1);
      else cijfers.unshift('1');
    }
    var schoon = cijfers.join('').replace(/^0+/, '');
    return { negatief: deel[1] === '-' && schoon !== '', cijfers: (nullen(3) + schoon).slice(-Math.max(3, schoon.length)) };
  }

  /**
   * Bedrag met euroteken, gelijk aan het filter `bedrag`.
   * @param {number|string} waarde
   * @param {string} [lang]  standaard de taal van <html lang>; onbekend geeft de NL-vorm
   * @returns {string}  leeg bij een ongeldige waarde
   */
  function bedrag(waarde, lang) {
    var uit = centen(waarde);
    if (!uit) return '';
    var vorm = VORM[String(lang || taal()).toLowerCase().slice(0, 2)] || VORM.nl;
    var heel = uit.cijfers.slice(0, -2).replace(/\B(?=(\d{3})+(?!\d))/g, vorm.duizend);
    return (uit.negatief ? '-' : '') + vorm.voor + heel + vorm.komma + uit.cijfers.slice(-2) + vorm.na;
  }

  window.BoBedrag = { bedrag: bedrag, taal: taal };
})();
