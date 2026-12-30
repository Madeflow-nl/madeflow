/**
 * Recepten per mail in de checkout (docs/features/digitale-download.md).
 *
 * Zitten er alleen recepten (digitale producten) in het mandje, dan is de
 * bestelling `digital`: geen bezorgen of ophalen, geen betaalkeuze, alleen je
 * gegevens en de knop "Bestel gratis". Een gemengd mandje blijft de gewone
 * checkout. De server toetst alles opnieuw (orders/services/digitaal.py); dit
 * script is alleen de weergave en de juiste `fulfilment_type` in de payload.
 *
 * Mixins op `checkout()` (checkout.js) en `mobileCartDrawer()` (checkout-drawer.js),
 * zelfde patroon als checkout-gift-state.js. Safari 14 / iOS 14 baseline.
 */
window.CheckoutDigitaal = (function () {
  'use strict';

  var KNOP = 'Bestel gratis';
  // Knoptekst in de paginataal (49T013); zonder catalogus woordelijk NL.
  function knop() {
    return window.django && typeof django.gettext === 'function' ? django.gettext('Bestel gratis') : KNOP;
  }

  function alleenRecepten(items) {
    if (!items || !items.length) return false;
    for (var i = 0; i < items.length; i++) {
      if (!items[i].is_digitaal) return false;
    }
    return true;
  }

  /** Vervang een getter door een versie die bij alleen recepten iets anders zegt. */
  function wrapGetter(target, name, fn) {
    var descriptor = Object.getOwnPropertyDescriptor(target, name);
    if (!descriptor || !descriptor.get) return;
    var base = descriptor.get;
    Object.defineProperty(target, name, {
      configurable: true,
      enumerable: true,
      get: function () { return fn.call(this, base.call(this)); }
    });
  }

  function common(target) {
    Object.defineProperty(target, 'alleenRecepten', {
      configurable: true,
      enumerable: true,
      get: function () { return alleenRecepten(this.items); }
    });
    // Gratis: geen betaalkeuze, geen minimumbedrag, één knop.
    wrapGetter(target, 'noPaymentMethods', function (base) { return this.alleenRecepten ? false : base; });
    wrapGetter(target, 'hasMultiplePaymentMethods', function (base) { return this.alleenRecepten ? false : base; });
    wrapGetter(target, 'belowMinimum', function (base) { return this.alleenRecepten ? false : base; });
    return target;
  }

  /** checkout(): de soort bestelling volgt het mandje, de knop zegt "Bestel gratis". */
  function extendCheckout(target) {
    common(target);
    wrapGetter(target, 'payButtonLabel', function (base) { return this.alleenRecepten ? knop() : base; });
    var standaard = target.fulfilmentType;
    target.zetDigitaal = function () {
      if (this.alleenRecepten) {
        this.fulfilmentType = 'digital';
      } else if (this.fulfilmentType === 'digital') {
        this.fulfilmentType = standaard;
      }
    };
    return target;
  }

  /** mobileCartDrawer(): dezelfde knop in de onderbalk, meteen bestellen. */
  function extendDrawer(target) {
    common(target);
    wrapGetter(target, 'ctaLabel', function (base) { return this.alleenRecepten ? knop() : base; });
    return target;
  }

  return { alleenRecepten: alleenRecepten, extendCheckout: extendCheckout, extendDrawer: extendDrawer };
})();
