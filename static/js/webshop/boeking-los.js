/**
 * Boekingen gaan los (docs/features/boeking-product.md).
 *
 * Een boeking (workshop, proeverij) staat altijd alleen in het mandje. Wie een
 * boeking toevoegt aan een mandje met andere producten, of iets anders aan een
 * mandje met een boeking, krijgt de melding "Een workshop boek je los" met twee
 * wegen: het mandje legen en dit toevoegen, of terug naar het mandje.
 *
 * - `BoekingLos.mengt(cart, item)`: pure regel, gebruikt door addToCart.
 * - Alpine-component `boekingLos`: de melding. Luistert op het venster-event
 *   `boeking-los-melding` ({item}), zodat de toevoeg-plekken niets van de modal
 *   hoeven te weten.
 *
 * Alleen weergave: de server weigert een gemengde bestelling hoe dan ook
 * (OrderCreateSerializer + place_webshop_order).
 *
 * Safari 14 / iOS 14 baseline: var/function, geen optional chaining.
 */
window.BoekingLos = (function () {
  'use strict';

  /**
   * Zou dit item het mandje mengen? Een leeg mandje mengt nooit; dezelfde
   * boeking opnieuw toevoegen (zelfde cart_key) ook niet.
   * @param {Array} cart  huidige mandje-regels
   * @param {{cart_key:string, is_boeking:boolean}} item  het nieuwe item
   * @returns {boolean}
   */
  function mengt(cart, item) {
    if (!cart || cart.length === 0 || !item) return false;
    var boekingInMandje = false;
    for (var i = 0; i < cart.length; i++) {
      if (cart[i] && cart[i].is_boeking) boekingInMandje = true;
    }
    if (!item.is_boeking && !boekingInMandje) return false;
    return !(cart.length === 1 && cart[0].cart_key === item.cart_key);
  }

  /**
   * Mag de boeklink het mandje zonder vragen vervangen? Ja bij een leeg mandje of
   * een mandje met alleen dezelfde boeking (bijvoorbeeld een tweede klik op de link).
   */
  function magVervangen(cart, item) {
    if (!cart || cart.length === 0) return true;
    for (var i = 0; i < cart.length; i++) {
      if (!cart[i] || cart[i].product_id !== item.product_id) return false;
    }
    return true;
  }

  return { mengt: mengt, magVervangen: magVervangen };
})();

document.addEventListener('alpine:init', function () {
  // Meldingtekst in de paginataal via de JS-catalogus (49T038); zonder catalogus NL.
  function gettext(s) {
    return window.django && typeof django.gettext === 'function' ? django.gettext(s) : s;
  }

  Alpine.data('boekingLos', function () {
    return {
      item: null,
      checkoutUrl: '/bestellen/',
      cartUrl: '/winkelwagen/',

      init: function () {
        if (this.$el.dataset.checkoutUrl) this.checkoutUrl = this.$el.dataset.checkoutUrl;
        if (this.$el.dataset.cartUrl) this.cartUrl = this.$el.dataset.cartUrl;
      },

      get isBoeking() {
        return !!(this.item && this.item.is_boeking);
      },

      get intro() {
        if (this.isBoeking) {
          return gettext('Je mandje heeft al andere producten. Rond eerst die bestelling af, of leeg je mandje om de workshop te boeken.');
        }
        return gettext('In je mandje zit een workshop. Rond eerst die boeking af, of leeg je mandje om dit product toe te voegen.');
      },

      get primaryLabel() {
        return this.isBoeking ? gettext('Mandje legen en boeken') : gettext('Mandje legen en toevoegen');
      },

      /** Handler voor het `boeking-los-melding`-event. */
      show: function (detail) {
        this.item = detail && detail.item ? detail.item : null;
      },

      close: function () {
        this.item = null;
      },

      /** Mandje vervangen door alleen dit item; een boeking gaat meteen naar afrekenen. */
      legenEnToevoegen: function () {
        var item = this.item;
        if (!item) return;
        var boeking = !!item.is_boeking;
        try {
          localStorage.setItem('cart', JSON.stringify([item]));
        } catch (e) {
          this.close();
          return;
        }
        // cart-updated zet ook de houdbaarheidsstempel (cart-expiry.js).
        window.dispatchEvent(new CustomEvent('cart-updated'));
        this.close();
        if (boeking) window.location.href = this.checkoutUrl;
      },

      /** Zelfde keuze als het mandje-icoon in de kop: drawer als die er is, anders de mandjepagina. */
      terugNaarMandje: function () {
        this.close();
        if (window.innerWidth <= 1440 && document.querySelector('.cart-drawer')) {
          window.dispatchEvent(new CustomEvent('open-cart-drawer'));
        } else {
          window.location.href = this.cartUrl;
        }
      }
    };
  });

  /**
   * Boeklink-pagina (/boek/<id>/, templates/webshop/boek.html): zet het item uit
   * de json_script in het mandje en open de afrekenpagina. Staat er al iets
   * anders in het mandje, dan eerst de melding (component boekingLos).
   */
  Alpine.data('boekLink', function () {
    return {
      klaar: false,

      init: function () {
        var self = this;
        var item = null;
        var cart = [];
        try {
          item = JSON.parse(document.getElementById(this.$el.dataset.itemId).textContent);
          cart = JSON.parse(localStorage.getItem('cart') || '[]');
        } catch (e) {
          this.klaar = true;
          return;
        }
        if (!Array.isArray(cart)) cart = [];
        if (!BoekingLos.magVervangen(cart, item)) {
          this.klaar = true;
          this.$nextTick(function () {
            window.dispatchEvent(new CustomEvent('boeking-los-melding', { detail: { item: item } }));
          });
          return;
        }
        try {
          localStorage.setItem('cart', JSON.stringify([item]));
        } catch (e) {
          this.klaar = true;
          return;
        }
        // cart-updated zet ook de houdbaarheidsstempel (cart-expiry.js).
        window.dispatchEvent(new CustomEvent('cart-updated'));
        window.location.replace(self.$el.dataset.checkoutUrl || '/bestellen/');
      }
    };
  });
});
