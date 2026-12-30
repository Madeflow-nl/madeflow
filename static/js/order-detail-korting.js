/**
 * Actiekorting op de backoffice-orderdetail (docs/features/actiecodes.md, koude blik 17 nov).
 *
 * De korting zit bevroren in het regeltotaal (`total_price` + `total_tax`); de stukprijs blijft
 * de catalogusprijs. Een gekorte regel met hetzelfde aantal en dezelfde stukprijs als op de
 * server houdt dat bevroren totaal, net als `keeps_frozen_discount` bij het opslaan. Een ander
 * aantal tegen dezelfde stukprijs houdt de korting per stuk (besluit 12): de pagina rekent het
 * voorbeeld zoals `pricing.vat.rescale_line_discount` (gekort regeltotaal half-up op centen).
 * Een andere stukprijs is herprijzen: weer aantal x stukprijs, zonder korting. Na opslaan
 * volgen regel en korting het antwoord van de server.
 *
 * Losse functies zonder Alpine; order-detail.js roept ze aan vanuit lineTotal, de totalen en
 * na laden/opslaan. Moderne backoffice-JS mag, maar dit blijft ES5.
 */
window.OrderDetailKorting = (function () {
  'use strict';

  function money(value) { return (parseFloat(value) || 0).toFixed(2); }
  function cents(value) { return Math.round((parseFloat(value) || 0) * 100); }
  function halfUp(value) { return Math.floor(value + 0.5); }

  /** Regeltotaal en korting zoals de server ze zou rekenen, of null zonder korting. */
  function current(line) {
    if (!(parseFloat(line.promoDiscount) > 0) || line.totalIncl == null) return null;
    if (money(line.unitPriceIncl) !== line._savedUnitPriceIncl) return null;
    var qty = parseInt(line.quantity, 10) || 0;
    var oldQty = line._savedQuantity;
    if (qty === oldQty) {
      return { incl: parseFloat(line.totalIncl) || 0, excl: parseFloat(line.totalPriceExcl) || 0,
        discount: money(line.promoDiscount) };
    }
    if (qty <= 0 || !(oldQty > 0)) return null;
    var gross = cents(line.unitPriceIncl) * qty;
    var net = halfUp(gross - cents(line.promoDiscount) * qty / oldQty);
    var discount = Math.min(Math.max(gross - net, 0), gross);
    var incl = gross - discount;
    var rate = (parseFloat(line.taxRatePct) || 0) / 100;
    var tax = rate > 0 ? halfUp(incl * rate / (1 + rate)) : 0;
    return { incl: incl / 100, excl: (incl - tax) / 100, discount: (discount / 100).toFixed(2) };
  }

  /** Aantal en stukprijs zoals ze op de server staan (na laden of opslaan). */
  function remember(lines) {
    lines.forEach(function (line) {
      line._savedQuantity = parseInt(line.quantity, 10) || 0;
      line._savedUnitPriceIncl = money(line.unitPriceIncl);
    });
  }

  /** Na opslaan: bedragen en korting uit het serverantwoord (`saved`), anders weg bij herprijzen. */
  function afterSaved(lines, saved) {
    var byId = {};
    (saved || []).forEach(function (row) { byId[row.id] = row; });
    lines.forEach(function (line) {
      var row = byId[line.id];
      if (row && row.promo_discount !== undefined) {
        line.promoDiscount = row.promo_discount;
        line.totalIncl = row.line_total;
        line.totalPriceExcl = row.total_price_excl;
        line.totalTax = row.total_tax;
      } else if (!current(line)) {
        line.promoDiscount = '0.00';
      }
    });
    remember(lines);
  }

  return {
    remember: remember,
    afterSaved: afterSaved,
    /** Kortingsdeel incl. btw ('0.94') van een gekorte regel, anders ''. */
    discount: function (line) { var c = current(line); return c ? c.discount : ''; },
    /** Regeltotaal incl. btw van een gekorte regel, of null als de regel zonder korting rekent. */
    frozenIncl: function (line) { var c = current(line); return c ? c.incl : null; },
    /** Regeltotaal excl. btw van een gekorte regel, of null. */
    frozenExcl: function (line) { var c = current(line); return c ? c.excl : null; }
  };
})();
