/**
 * Mandje-toevoegen: één plek die een product in het mandje (localStorage 'cart') zet.
 *
 * Gebruikt door de webshop (`products-page.js`, addToCart) en de productpagina
 * (`winkel-product.js`), zodat beide hetzelfde mandje vullen met dezelfde regel
 * (docs/features/winkelpaginas.md, "Op het bestel-domein"). De keuzes vooraf (zak
 * kiezen, dag vragen via Voordeur) blijven bij de aanroeper; deze module rekent
 * alleen de mandjesregel uit en schrijft hem weg. Prijs en beschikbaarheid toetst de
 * checkout opnieuw.
 *
 * Safari 14 / iOS 14 baseline: var/function, geen `?.`, `??`.
 */
(function () {
  'use strict';

  function lees() {
    try {
      return JSON.parse(localStorage.getItem('cart') || '[]');
    } catch (e) {
      return [];
    }
  }

  /** De mandjesregel voor product (+ zak, opties, tekst); cart_key maakt elke combinatie uniek. */
  function regel(product, variant, qty, opties, customText, customTextFee) {
    opties = opties || [];
    var productId = variant ? variant.id : product.id;
    var optionIds = opties.map(function (o) { return o.id; }).sort();
    // Cart-key bevat custom_text zodat verschillende teksten aparte regels worden.
    var textKey = customText ? '|t=' + encodeURIComponent(customText) : '';
    var bron = variant || product;
    return {
      cart_key: productId + ':' + optionIds.join(',') + textKey,
      product_id: productId,
      name: product.name + (variant ? ' (' + variant.variant_name + ')' : ''),
      price: variant ? variant.price : product.price,
      vat_slug: product.vat_slug || 'laag',
      // Mandje toont 32 px: de kleine foto (docs/features/snelle-productfotos.md).
      image: product.image_small || product.image,
      quantity: product.is_digitaal ? 1 : qty,
      selected_option_ids: optionIds,
      // Getoonde taal en versie per optie (checkout-content-version.js).
      shown_options: window.CheckoutContentVersion ? CheckoutContentVersion.shownOptions(opties) : undefined,
      options_display: opties.map(function (o) { return { name: o.name, price: o.price_adjustment }; }),
      options_total: opties.reduce(function (som, o) { return som + (parseFloat(o.price_adjustment) || 0); }, 0),
      custom_text: customText,
      custom_text_fee: customTextFee,
      max_available: bron.availability ? bron.availability.available : null,
      is_boeking: !!product.is_boeking,
      is_digitaal: !!product.is_digitaal
    };
  }

  /**
   * Zet *item* in het mandje. Geeft 'los' als een boeking niet mag mengen (boeking-los.js
   * toont dan zelf de melding), anders 'erin'.
   */
  function zet(item, qty) {
    var cart = lees();
    if (window.BoekingLos && BoekingLos.mengt(cart, item)) {
      item.quantity = 1;
      window.dispatchEvent(new CustomEvent('boeking-los-melding', { detail: { item: item } }));
      return 'los';
    }
    var bestaand = null;
    for (var i = 0; i < cart.length; i++) {
      if (cart[i].cart_key === item.cart_key) bestaand = cart[i];
    }
    if (bestaand) {
      // Een boeking of recept telt niet op: één keer is genoeg.
      if (!item.is_boeking && !item.is_digitaal) bestaand.quantity += qty;
      bestaand.max_available = item.max_available;
      bestaand.shown_options = item.shown_options;
    } else {
      cart.push(item);
    }
    localStorage.setItem('cart', JSON.stringify(cart));
    window.dispatchEvent(new CustomEvent('cart-updated'));
    return 'erin';
  }

  /** Na toevoegen: mobiel de mandjeslade open, desktop een korte melding via *toast*. */
  function laatZien(qty, naam, toast) {
    if (window.innerWidth < 960) {
      setTimeout(function () {
        window.dispatchEvent(new CustomEvent('auto-open-cart-drawer'));
      }, 300);
    } else if (toast) {
      toast(qty, naam);
    }
  }

  window.MandjeToevoegen = { regel: regel, zet: zet, laatZien: laatZien };
})();
