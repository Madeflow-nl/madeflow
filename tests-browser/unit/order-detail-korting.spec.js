// Backoffice-orderdetail met actiekorting (static/js/order-detail-korting.js + order-detail.js, koude blik 17 nov, bevinding 4).
// Borgt: een gekorte regel toont zijn bevroren regeltotaal en de korting; Subtotaal, BTW en
// Totaal tellen de gekorte bedragen op; een gewijzigde regel verliest de korting (zoals de server).

const { test, expect } = require('@playwright/test');

const DATA = {
  orderId: 7, isStaff: true, molliePaidAmount: null, splitLogs: {},
  orderLines: [
    { id: 1, productName: 'Desem', quantity: 2, unitPriceIncl: '5.00', totalIncl: '9.06',
      totalPriceExcl: '8.31', totalTax: '0.75', promoDiscount: '0.94', taxRatePct: 9 },
    { id: 2, productName: 'Pakket', quantity: 1, unitPriceIncl: '4.95', totalIncl: '4.95',
      totalPriceExcl: '4.09', totalTax: '0.86', promoDiscount: '0.00', taxRatePct: 21, isShippingFee: true },
  ],
};

async function laad(page) {
  await page.goto('/');
  await page.evaluate((data) => {
    const el = document.createElement('script');
    el.type = 'application/json';
    el.id = 'order-data-json';
    el.textContent = JSON.stringify(data);
    document.body.appendChild(el);
    window.Alpine = { data: (name, fn) => { window.__orderDetail = fn; } };
  }, DATA);
  // Zelfde scripts en volgorde als de pagina: bedrag.js via templates/base.html, de rest
  // via templates/orders/order_detail.html (order-detail.js roept ze aan in init()).
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/order-detail-korting.js' });
  await page.addScriptTag({ url: '/static/js/order-detail-refund.js' });
  await page.addScriptTag({ url: '/static/js/order-detail.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

test('gekorte regel: bevroren regeltotaal, korting zichtbaar, totalen gekort', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const c = window.__orderDetail();
    c.init();
    const a = c.orderLines[0];
    return { line: c.lineTotal(a), korting: c.lineDiscount(a), plain: c.lineDiscount(c.orderLines[1]),
      total: c.orderTotal, excl: c.orderTotalExcl, tax: c.orderTotalTax };
  });
  expect(r).toEqual({ line: '9.06', korting: '0.94', plain: '', total: '14.01', excl: '12.40', tax: '1.61' });
});

test('ander aantal houdt de korting per stuk; andere prijs verliest hem (besluit 12)', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const c = window.__orderDetail();
    c.init();
    const a = c.orderLines[0];
    a.quantity = 3;
    const meer = { line: c.lineTotal(a), korting: c.lineDiscount(a), total: c.orderTotal };
    a.quantity = 1;
    const minder = { line: c.lineTotal(a), korting: c.lineDiscount(a) };
    a.quantity = 2;
    const terug = { line: c.lineTotal(a), korting: c.lineDiscount(a) };
    a.unitPriceIncl = '5.50';
    const prijs = { line: c.lineTotal(a), korting: c.lineDiscount(a) };
    return { meer, minder, terug, prijs };
  });
  // 3 x 5,00 = 15,00 min 0,94 x 3/2 = 1,41 (regeltotaal half-up, zoals pricing.vat).
  expect(r.meer).toEqual({ line: '13.59', korting: '1.41', total: '18.54' });
  expect(r.minder).toEqual({ line: '4.53', korting: '0.47' });
  expect(r.terug).toEqual({ line: '9.06', korting: '0.94' });
  expect(r.prijs).toEqual({ line: '11.00', korting: '' });
});

test('na opslaan volgen regel en korting de server', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(() => {
    const c = window.__orderDetail();
    c.init();
    const a = c.orderLines[0];
    a.quantity = 3;
    window.OrderDetailKorting.afterSaved(c.orderLines, [{ id: 1, quantity: 3, line_total: '13.59',
      total_price_excl: '12.47', total_tax: '1.12', promo_discount: '1.41' }]);
    const bewaard = { line: c.lineTotal(a), korting: c.lineDiscount(a), excl: c.orderTotalExcl };
    a.unitPriceIncl = '5.50';
    window.OrderDetailKorting.afterSaved(c.orderLines, [{ id: 1, quantity: 3, line_total: '16.50',
      total_price_excl: '15.14', total_tax: '1.36', promo_discount: '0.00' }]);
    return { bewaard, herprijsd: { line: c.lineTotal(a), korting: c.lineDiscount(a) } };
  });
  expect(r.bewaard).toEqual({ line: '13.59', korting: '1.41', excl: '16.56' });
  expect(r.herprijsd).toEqual({ line: '16.50', korting: '' });
});
