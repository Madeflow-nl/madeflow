/**
 * Houdt de zoekbalk van de winkelweergave (.winkel-boven, sticky) net onder wat er
 * al aan de bovenkant vast staat: de kop en de datumbalk. Meet die en zet
 * --winkel-boven-top. Safari 14 baseline: var/function.
 */
(function () {
  'use strict';
  function onderkant(el) {
    if (!el) return 0;
    var st = window.getComputedStyle(el);
    if (st.position !== 'sticky' && st.position !== 'fixed') return 0;
    if (st.display === 'none') return 0;
    return (parseFloat(st.top) || 0) + el.getBoundingClientRect().height;
  }
  function zet() {
    var top = Math.max(
      onderkant(document.querySelector('.header')),
      onderkant(document.querySelector('.date-bar'))
    );
    document.documentElement.style.setProperty('--winkel-boven-top', Math.round(top) + 'px');
  }
  window.addEventListener('resize', zet);
  document.addEventListener('DOMContentLoaded', zet);
  window.addEventListener('load', zet);
})();
