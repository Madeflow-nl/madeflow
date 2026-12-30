/* Kleine productfoto's vloeien zacht in zodra ze geladen zijn
 * (docs/features/snelle-productfotos.md).
 *
 * Een <img class="mf-fade"> start pas onzichtbaar als dit script draait: het zet
 * `mf-fade-aan` op <html>. Zonder JS (of als dit faalt) blijven de foto's gewoon
 * zichtbaar. Laad en fout vangen we in de capture-fase op document, zodat ook
 * foto's die Alpine later invoegt (x-if/x-for) meedoen. Safari 14: alleen
 * classList, querySelectorAll en addEventListener.
 */
(function () {
  'use strict';
  var root = document.documentElement;
  if (!root || !root.classList || !document.addEventListener) return;

  function markeer(el) {
    if (el && el.tagName === 'IMG' && el.classList.contains('mf-fade')) {
      el.classList.add('is-geladen');
    }
  }

  function opEvent(e) { markeer(e.target); }

  // Vangnet: foto's die al klaar waren voor we luisterden (cache, terug-knop).
  function alKlaar() {
    var fotos = document.querySelectorAll('img.mf-fade:not(.is-geladen)');
    for (var i = 0; i < fotos.length; i++) {
      if (fotos[i].complete && fotos[i].getAttribute('src')) markeer(fotos[i]);
    }
  }

  document.addEventListener('load', opEvent, true);
  document.addEventListener('error', opEvent, true);
  document.addEventListener('DOMContentLoaded', alKlaar);
  window.addEventListener('pageshow', alKlaar);
  root.classList.add('mf-fade-aan');
})();
