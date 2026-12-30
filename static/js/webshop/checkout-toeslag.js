/**
 * Toeslag kleine bestelling op de afrekenpagina (docs/features/kleine-bestelling-toeslag.md).
 *
 * Leest `kleine_bestelling` uit checkout-config (`{grens, bedrag, vat_rate}` of null) en
 * rekent bij bezorgen onder de grens een eigen regel mee, met de zin "Nog N stuks, dan
 * vervalt de toeslag." Puur weergave: `create_order` rekent de toeslag bij bestellen zelf.
 * Zonder dit script of zonder de sleutel staat er geen toeslag op het scherm.
 *
 * Mixin op de Alpine-component `checkout()` (checkout.js), via `extend()` zodat de getters
 * getters blijven; wikkelt `totalAmount` en `vatAmount`. Safari 14 / iOS 14 baseline.
 */
window.CheckoutToeslag = (function () {
  'use strict';

  var mixin = {
    toeslagGrens: null,
    toeslagBedrag: 0,
    toeslagBtw: 0,

    /** Lees `kleine_bestelling` uit checkout-config; ontbreekt hij, dan geen toeslag. */
    applyToeslagConfig: function (config) {
      var k = config && config.kleine_bestelling;
      this.toeslagGrens = k ? (parseInt(k.grens, 10) || null) : null;
      this.toeslagBedrag = k ? (parseFloat(k.bedrag) || 0) : 0;
      this.toeslagBtw = k ? (parseFloat(k.vat_rate) || 0) : 0;
    },

    /** Stuks in de mand; verzendregels zitten nooit in de mand. */
    get toeslagStuks() {
      return this.items.reduce(function (som, item) { return som + (item.quantity || 0); }, 0);
    },

    /** Alleen bij bezorgen (niet afhalen, post, boeking of recepten) en onder de grens. */
    get toeslag() {
      if (!this.toeslagGrens || this.fulfilmentType !== 'delivery') return 0;
      if (this.verzendtZonderDag || this.isBoeking || this.alleenRecepten) return 0;
      return this.toeslagStuks < this.toeslagGrens ? this.toeslagBedrag : 0;
    },

    get toeslagHint() {
      if (!this.toeslag) return '';
      var nog = this.toeslagGrens - this.toeslagStuks;
      // Hele zin met meervoud in de paginataal (49T014); zonder catalogus woordelijk NL.
      var fmt = window.django && typeof django.ngettext === 'function'
        ? django.ngettext('Nog %(aantal)s stuk, dan vervalt de toeslag.', 'Nog %(aantal)s stuks, dan vervalt de toeslag.', nog)
        : (nog === 1 ? 'Nog %(aantal)s stuk, dan vervalt de toeslag.' : 'Nog %(aantal)s stuks, dan vervalt de toeslag.');
      return fmt.replace('%(aantal)s', String(nog));
    }
  };

  function wrap(target, name, fn) {
    var base = Object.getOwnPropertyDescriptor(target, name).get;
    Object.defineProperty(target, name, {
      configurable: true,
      enumerable: true,
      get: function () { return fn.call(this, base.call(this)); }
    });
  }

  function extend(target) {
    Object.defineProperties(target, Object.getOwnPropertyDescriptors(mixin));
    wrap(target, 'totalAmount', function (basis) { return basis + this.toeslag; });
    wrap(target, 'vatAmount', function (basis) {
      if (!this.toeslag || !this.toeslagBtw) return basis;
      return basis + this.toeslag * this.toeslagBtw / (100 + this.toeslagBtw);
    });
    return target;
  }

  return { extend: extend };
})();
