/**
 * Cadeaubroodje in het mandje buiten de checkout: bestelstart, assortiment en
 * productpagina (docs/features/broodje-als-cadeautje.md).
 *
 * Laadt na checkout-gift-state.js. Zet het cadeau uit deze tab terug en laat de
 * server het meteen toetsen (POST /cadeau/prijs/, readonly): alleen afhalen,
 * consumentenprijzen, geldig en ongebruikt. De betaalde mandregels rekent de
 * checkout; hier gaat het alleen om "zit het cadeau er nog geldig in".
 * Een vervallen cadeau verdwijnt als regel en wordt één melding.
 *
 * Safari 14 / iOS 14 baseline.
 */
window.GiftCart = (function () {
  'use strict';

  /** Afhaallocatie uit de URL van het assortiment (?location=), anders geen. */
  function locationFrom(search) {
    try {
      var value = parseInt(new URLSearchParams(search || '').get('location'), 10);
      return value > 0 ? value : null;
    } catch (e) { return null; }
  }

  function context(search) {
    return { lines: [], fulfilment_type: 'pickup', pickup_location_id: locationFrom(search) };
  }

  function start(store, search) {
    if (!store || !store.boot()) return false;
    store.requote(context(search), true);
    return true;
  }

  document.addEventListener('alpine:init', function () {
    if (window.Alpine && typeof Alpine.store === 'function') start(Alpine.store('gift'), window.location.search);
  });

  return { context: context, start: start };
})();
