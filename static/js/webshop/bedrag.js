/**
 * Bedragen in de paginataal (COMMIT_46C002), alleen voor weergave.
 *
 * NL houdt de bestaande opmaak van elke aanroeper: vreemd() geeft dan null en de aanroeper
 * valt terug op zijn eigen NL-code, zodat de NL-pagina woordelijk gelijk blijft. EN, DE en
 * FR krijgen een vaste uitkomst zonder browser-ICU (Safari 14 en Chrome verschillen in
 * spaties): EN "€1,234.50", DE "1.234,50 €", FR "1 234,50 €" (harde spaties).
 * Rekenwaarden blijven getallen; dit raakt alleen de getoonde tekst.
 */
(function () {
  'use strict';

  var NBSP = ' ';
  var VORM = {
    en: { duizend: ',', komma: '.', voor: '€', na: '' },
    de: { duizend: '.', komma: ',', voor: '', na: NBSP + '€' },
    fr: { duizend: NBSP, komma: ',', voor: '', na: NBSP + '€' },
  };

  function taal() {
    var lang = (document.documentElement.getAttribute('lang') || 'nl').toLowerCase();
    return lang.slice(0, 2);
  }

  /**
   * Bedrag in de paginataal, of null in het Nederlands (dan geldt de eigen NL-opmaak).
   * @param {number|string} bedrag
   * @param {string} [lang]  standaard de taal van <html lang>
   * @returns {string|null}
   */
  function vreemd(bedrag, lang) {
    var vorm = VORM[lang || taal()];
    if (!vorm) return null;
    var n = Number(bedrag);
    if (isNaN(n)) n = 0;
    var teken = n < 0 ? '-' : '';
    var delen = Math.abs(n).toFixed(2).split('.');
    var heel = delen[0].replace(/\B(?=(\d{3})+(?!\d))/g, vorm.duizend);
    return teken + vorm.voor + heel + vorm.komma + delen[1] + vorm.na;
  }

  window.WinkelBedrag = { vreemd: vreemd, taal: taal };
})();
