/**
 * Checkout met het actiecode-cadeau uit de deeplink (docs/features/actiecodes.md, Deeplink).
 *
 * Mixin naast checkout-promo-state.js, zoals checkout-digitaal.js naast checkout.js:
 *
 * - Ligt het cadeau in het mandje ($store.promoLink.inCart), dan zet de checkout de code
 *   in het gewone actiecodeveld ($store.promo) met de quote van de link. Daarmee tonen
 *   samenvatting, lade en verzendquote de cadeauregel zoals bij een ingetikte code, en
 *   gaat `promo_code` mee in de order. Zonder cadeau in het mandje gaat er niets mee
 *   (besluit 3a).
 * - Alleen het cadeau (geen eigen producten): geen terugsturen naar de winkel; bij
 *   afhalen geen betaalkeuze en de knop "Bestel gratis" (de server rekent € 0 en
 *   negeert een betaalwijze). Bezorgen of post alleen als de code "Ook per post" heeft;
 *   dan betaalt de klant de verzending met de gewone betaalstap.
 * - Haalt de klant de code weg in het actiecodeveld, dan is het cadeau "eruit"; met
 *   een lege mand gaat hij terug naar het assortiment, waar de banner het terugzetten biedt.
 * - Een code met een drempel (nog niet genoeg in het mandje) staat ook ingevuld; de
 *   gewone quote van het codeveld rekent dan met de producten.
 * - Kortingscode uit de link (euro, procent, sats): geen cadeau, geen "Bestel gratis". De
 *   code komt in het codeveld zonder de link-quote (die had een lege mand en geen
 *   betaalmethode); het codeveld quote opnieuw met de echte mand.
 * - Code zonder "Ook per post" en het cadeau in het mandje: alleen afhalen, ook met
 *   eigen producten erbij (koude blik 15 okt, 3).
 *
 * Safari 14 / iOS 14 baseline: ES5, geen optional chaining.
 */
window.CheckoutPromoCadeau = (function () {
  'use strict';

  var FREE_CTA = 'Bestel gratis';
  // Knoptekst in de paginataal (49T013); zonder catalogus woordelijk NL.
  function freeCta() {
    return window.django && typeof django.gettext === 'function' ? django.gettext('Bestel gratis') : FREE_CTA;
  }
  var SHOP_URL = '/assortiment/?browse=1';  // daar staat de banner, ook bij "Eerst de dag vragen"

  function linkOf(component) {
    return (component && component.$store && component.$store.promoLink) || null;
  }

  function promoOf(component) {
    return (component && component.$store && component.$store.promo) || null;
  }

  function giftOf(component) {
    return (component && component.$store && component.$store.gift) || null;
  }

  /** Alleen het actiecode-cadeau: geen eigen producten, geen cadeaubroodje, wel de code. */
  function only(component) {
    var l = linkOf(component);
    var g = giftOf(component);
    if (!l || !l.wantsCart || (g && g.active)) return false;
    return !component.items || component.items.length === 0;
  }

  function onlyFree(component) {
    var l = linkOf(component);
    return only(component) && !!(l && l.inCart) && component.fulfilmentType === 'pickup';
  }

  /** Vervang een getter door een versie die de basiswaarde kan aanpassen. */
  function wrapGetter(target, name, fn) {
    var desc = Object.getOwnPropertyDescriptor(target, name);
    if (!desc || !desc.get) return;
    var base = desc.get;
    Object.defineProperty(target, name, {
      configurable: true,
      enumerable: true,
      get: function () { return fn.call(this, base.call(this)); }
    });
  }

  function common(target) {
    // Mand niet leeg zolang het cadeau gewenst is (ook terwijl de quote nog loopt).
    wrapGetter(target, 'giftActive', function (base) { return base || only(this); });
    wrapGetter(target, 'giftBusy', function (base) {
      var l = linkOf(this);
      return base || (only(this) && !!l && !l.quote);
    });
    wrapGetter(target, 'noPaymentMethods', function (base) { return onlyFree(this) ? false : base; });
    wrapGetter(target, 'belowMinimum', function (base) { return only(this) ? false : base; });
    Object.defineProperty(target, 'promoGiftFree', {
      configurable: true, enumerable: true,
      get: function () { return onlyFree(this); }
    });
    /** Bezorgen of post kiezen mag alleen met "Ook per post" (verder zoals het cadeaubroodje). */
    Object.defineProperty(target, 'promoLinkPost', {
      configurable: true, enumerable: true,
      get: function () { var l = linkOf(this); return only(this) && !!l && l.allowsPost === true; }
    });
    /** Cadeau in het mandje van een code zonder "Ook per post": de keuze bezorgen valt weg. */
    Object.defineProperty(target, 'promoPickupOnly', {
      configurable: true, enumerable: true,
      get: function () { var l = linkOf(this); return !!(l && l.inCart && l.allowsPost === false); }
    });
    return target;
  }

  function below(l) {
    return !!(l && l.code && !l.dismissed && l.quote && l.quote.status === 'onder_drempel');
  }

  function discount(l) {
    return !!(l && l.code && !l.dismissed && l.pendingDiscount);
  }

  /** De code in het actiecodeveld: met het cadeau in het mandje, met een drempel of als korting. */
  function handOff(component) {
    var l = linkOf(component);
    var p = promoOf(component);
    if (!l || !p || !(l.inCart || below(l) || discount(l))) return;
    if (p.code !== l.code) {
      p.input = l.code;
      p.code = l.code;
      p.error = '';
    }
    if (!p.quote && l.inCart) p.quote = l.quote;
    if (component.items.length > 0 && p.schedule) p.schedule();
  }

  function onQuote(component) {
    var l = linkOf(component);
    if (!l || !l.code) return;
    if (!l.inCart && only(component)) {
      // Actie voorbij of op en verder niets in het mandje: terug naar de winkel (banner).
      if (component.items.length === 0 && !(giftOf(component) && giftOf(component).active)) {
        window.location.href = SHOP_URL;
      }
      return;
    }
    if (component.promoPickupOnly && component.fulfilmentType === 'delivery' && component._fulfilmentMode !== 'delivery_only') {
      component.fulfilmentType = 'pickup';
    }
    handOff(component);
  }

  /** Mixin op checkout(): init-haak, overdracht naar het codeveld, knoptekst. */
  function extendCheckout(target) {
    common(target);
    wrapGetter(target, 'payButtonLabel', function (base) { return onlyFree(this) ? freeCta() : base; });
    var baseInit = target.initGift;
    target.initGift = function () {
      var had = baseInit ? baseInit.call(this) : false;
      var l = linkOf(this);
      if (!l || !l.code) return had;
      var self = this;
      if (only(this) && this.fulfilmentType === 'delivery' && this._fulfilmentMode !== 'delivery_only') {
        this.fulfilmentType = 'pickup';  // tot de quote zegt dat post mag
      }
      this.$watch('$store.promoLink.quote', function () { onQuote(self); });
      this.$watch('$store.promo.code', function (code) {
        var link = linkOf(self);
        if (code || !link) return;
        if (below(link) || discount(link)) { link.dismiss(); return; }  // weggehaald: niet terugzetten
        if (!link.inCart) return;
        link.remove();  // code weggehaald = cadeau eruit (besluit 3a)
        if (self.items.length === 0) window.location.href = SHOP_URL;
      });
      if (l.quote) onQuote(this);
      return had || only(this);
    };
    return target;
  }

  /** Mixin op mobileCartDrawer(): zelfde knop en mand als het formulier. */
  function extendDrawer(target) {
    common(target);
    wrapGetter(target, 'ctaLabel', function (base) { return onlyFree(this) ? freeCta() : base; });
    wrapGetter(target, 'hasMultiplePaymentMethods', function (base) { return onlyFree(this) ? false : base; });
    return target;
  }

  return { extendCheckout: extendCheckout, extendDrawer: extendDrawer, only: only, handOff: handOff, FREE_CTA: FREE_CTA };
})();
