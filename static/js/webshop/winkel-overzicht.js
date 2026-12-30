/**
 * Winkeloverzicht in het webshopjasje (templates/webshop/winkel/overzicht.html): koppel de
 * pijltjes en de scrollstand aan de server-gerenderde schuifrijen, zoals het assortiment dat
 * met x-init doet (winkel-rijen.js). Zonder JavaScript scrollen de rijen gewoon opzij.
 * Safari 14 baseline: var/function.
 */
(function () {
  'use strict';
  function start() {
    if (!window.WinkelRijen || !window.WinkelRijen.rijInit) return;
    var rijen = document.querySelectorAll('[data-winkel-rij]');
    for (var i = 0; i < rijen.length; i++) window.WinkelRijen.rijInit(rijen[i]);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
