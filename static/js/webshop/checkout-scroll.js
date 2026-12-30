/**
 * Zachte scroll na een keuze op de afrekenpagina (docs/features/checkout-post.md, punt 3).
 *
 * Regel: de pagina beweegt alleen als het volgende blok net onder de rand van het
 * scherm staat (hooguit MARGE px eronder). Dan schuift hij zo ver dat de bovenkant
 * van dat blok in beeld komt, niet verder. Staat het blok al (deels) in beeld, of
 * staat er meer tussen dat de klant nog moet lezen (zoals "We versturen donderdag
 * 8 oktober"), dan blijft de pagina staan en scrollt de klant zelf.
 *
 * `focusUitverkocht` (checkout-uitverkocht.js) en de foutmeldingen scrollen bewust
 * wel: daar moet de klant iets zien. Die lopen niet via deze helper.
 *
 * Safari 14 / iOS 14 baseline: geen `?.` of `??`.
 */
window.CheckoutScroll = (function () {
  'use strict';

  var MARGE = 120;
  var ZICHTBAAR = 0.4;  // bovenkant van het doel komt op 60% van de schermhoogte

  /** Hoeveel px moet de pagina omlaag? 0 = blijven staan. Puur, voor de tests. */
  function afstand(top, schermHoogte) {
    if (top < schermHoogte) return 0;  // al in beeld (of erboven: niet terugspringen)
    if (top - schermHoogte > MARGE) return 0;  // er staat meer tussen
    return Math.round(top - schermHoogte * (1 - ZICHTBAAR));
  }

  /** Scroll naar `selector` volgens de regel; geen element = niets. */
  function naar(selector) {
    var el = document.querySelector(selector);
    if (!el) return 0;
    var dy = afstand(el.getBoundingClientRect().top, window.innerHeight);
    if (dy > 0) window.scrollBy({ top: dy, behavior: 'smooth' });
    return dy;
  }

  return { naar: naar, afstand: afstand, MARGE: MARGE };
})();
