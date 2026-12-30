/**
 * Open order buiten de checkout (docs/features/checkout-post.md, punt 5).
 *
 * - Bevestigingspagina (`#bevestiging-mandje`, data-betaald="1"): pas hier gaat het
 *   mandje leeg, en alleen als de open order in deze browser deze order is en het
 *   mandje sindsdien niet veranderde. Een oude
 *   bevestigingslink uit een mail wist zo nooit een nieuw mandje.
 * - "Betaling niet afgerond" / "mislukt" (`[data-open-order-aanpassen]`): "Iets
 *   aanpassen in je bestelling" laat de order vervallen en gaat terug naar de checkout,
 *   waar het mandje nog staat. Al betaald: door naar de bevestiging. De knop verschijnt
 *   alleen als deze browser de open order (en dus het mandje) van deze order heeft.
 *
 * Los bestand (CSP: geen inline script). Safari 14 / iOS 14: geen `?.` of `??`.
 */
(function () {
  'use strict';

  var SLEUTEL = 'open_order';
  // Melding in de paginataal (81T009); zonder catalogus woordelijk NL.
  function nietGelukt() {
    var nl = 'Dat lukte nu niet. Probeer het zo nog eens.';
    return window.django && typeof django.gettext === 'function' ? django.gettext('Dat lukte nu niet. Probeer het zo nog eens.') : nl;
  }

  function opgeslagen() {
    try {
      return JSON.parse(localStorage.getItem(SLEUTEL) || 'null');
    } catch (e) {
      return null;
    }
  }

  function opgeslagenToken() {
    var waarde = opgeslagen();
    return waarde && waarde.token ? String(waarde.token) : '';
  }

  /**
   * Mandje wissen als het nog precies dat van deze order is; kwam er in een ander
   * tabblad iets bij, dan gaat alleen het betaalde eraf. `open_order` gaat altijd weg.
   */
  function wisNaBetaling(token) {
    if (!token || opgeslagenToken() !== token) return;
    var waarde = opgeslagen();
    try {
      if (waarde.mandje && localStorage.getItem('cart') === waarde.mandje) {
        localStorage.removeItem('cart');
        localStorage.removeItem('checkout_preselect');
        sessionStorage.removeItem('checkout_gift');
      } else if (waarde.mandje && window.CartExpiry) {
        // Er kwam intussen iets bij: alleen het betaalde eraf (cart-expiry.js).
        var rest = window.CartExpiry.zonderBetaald(localStorage.getItem('cart'), waarde.mandje);
        if (rest) localStorage.setItem('cart', rest);
        else localStorage.removeItem('cart');
      }
      localStorage.removeItem(SLEUTEL);
    } catch (e) { /* opslag geblokkeerd */ }
    window.dispatchEvent(new CustomEvent('cart-updated'));
  }

  function aanpassen(knop) {
    var fout = document.querySelector('[data-open-order-fout]');
    knop.disabled = true;
    if (fout) { fout.textContent = ''; fout.hidden = true; }
    fetch('/api/open-order/' + knop.getAttribute('data-token') + '/aanpassen/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' }
    }).then(function (res) {
      if (res.status === 404) return { toestand: 'vervallen' };
      if (!res.ok) throw new Error('aanpassen ' + res.status);
      return res.json();
    }).then(function (data) {
      if (data.toestand === 'betaald' && data.bevestiging_url) {
        window.location.href = data.bevestiging_url;
        return;
      }
      try { localStorage.removeItem(SLEUTEL); } catch (e) { /* opslag geblokkeerd */ }
      window.location.href = knop.getAttribute('data-checkout-url') || '/';
    }).catch(function () {
      knop.disabled = false;
      if (fout) { fout.textContent = nietGelukt(); fout.hidden = false; }
    });
  }

  var bevestiging = document.getElementById('bevestiging-mandje');
  if (bevestiging && bevestiging.getAttribute('data-betaald') === '1') {
    wisNaBetaling(bevestiging.getAttribute('data-token'));
  }
  var knop = document.querySelector('[data-open-order-aanpassen]');
  if (knop && opgeslagenToken() === knop.getAttribute('data-token')) {
    knop.hidden = false;
    knop.addEventListener('click', function () { aanpassen(knop); });
  }

  window.OpenOrderPagina = { wisNaBetaling: wisNaBetaling };
})();
