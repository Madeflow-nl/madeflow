/**
 * Capacity-modal op de backoffice-orderdetail (docs/features/deegcap-automatisch.md).
 *
 * De regel-API's zetten bij elke cap-weigering `capacity: true` en `capacity_problems` in de
 * 400-JSON. order-detail.js opent de "Toch doorzetten"-vraag op die vlag; dit bestand vult de
 * modal-state. Bij een deegpot-tekort gaat het om kilo's in de bak, niet om stuks: dan blijven
 * de aantallen leeg en toont de modal de foutzin van de server (die noemt bak en kilo's).
 *
 * Losse functies zonder Alpine. ES5, zoals de rest van de backoffice-JS.
 */
window.OrderDetailCapaciteit = (function () {
  'use strict';

  /**
   * Productnaam en aantallen uit een product-plafond-melding:
   *   "Wijziging niet mogelijk: <naam> - nog <N> beschikbaar (gevraagd: <M>)."
   */
  function parse(message) {
    var nameMatch = message.match(/(?:mogelijk|nog mogelijk)[^:]*:\s*(.+?)\s+-\s+nog/i);
    var availMatch = message.match(/nog\s+(\d+)\s+beschikbaar/i);
    var reqMatch = message.match(/gevraagd:\s*(\d+)/i);
    var available = availMatch ? parseInt(availMatch[1], 10) : null;
    var requested = reqMatch ? parseInt(reqMatch[1], 10) : null;
    var overage = (available !== null && requested !== null)
      ? Math.max(0, requested - available) : null;
    return {
      productName: nameMatch ? nameMatch[1].trim() : '',
      available: available,
      requested: requested,
      overage: overage
    };
  }

  /** De cijfers uit `capacity_problems`: die kloppen in elke taal, de zin alleen in het Nederlands. */
  function uitProblemen(lijst) {
    var p = lijst[0];
    var av = p ? parseInt(p.available, 10) : NaN, rq = p ? parseInt(p.requested, 10) : NaN;
    if (isNaN(av) || isNaN(rq)) return null;
    return { productName: p.product_name || '', available: av, requested: rq, overage: Math.max(0, rq - av) };
  }

  /** Vult de modal-state en opent hem; `retry` doet de actie opnieuw met force. */
  function vulModal(modal, err, problems, productName, retry) {
    var lijst = problems || [];
    var isPot = lijst.some(function (p) { return !!p.pool_name; });
    var parsed = isPot
      ? { productName: '', available: null, requested: null, overage: null }
      : (uitProblemen(lijst) || parse(err));
    modal.productName = productName || parsed.productName || gettext('dit product');
    modal.available = parsed.available;
    modal.requested = parsed.requested;
    modal.overage = parsed.overage;
    modal.rawMessage = err;
    modal.problems = lijst;
    modal.isPot = isPot;
    modal._retry = retry;
    modal.open = true;
  }

  return { parse: parse, vulModal: vulModal };
})();
