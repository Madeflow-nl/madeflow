// Browser-unit-test: korting aan de kassa (static/js/kassa/korting.js, PLAN_KASSA_ACTIECODES).
//
// De kassa rekent alleen voor de weergave; de payload draagt soort + getal of de code,
// nooit een bedrag. Afronding zoals de server (centen, half naar boven): 10% van 21,75 = 2,18.

const { test, expect } = require('@playwright/test');

const KEY = 'kassa_test_korting_cart';

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_losse_bon.js' });
  await page.addScriptTag({ url: '/static/js/kassa/korting.js' });
  await page.addScriptTag({ url: '/static/js/kassa/pin_feedback.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_betalen.js' });
  await page.addScriptTag({ url: '/static/js/kassa/verkoop.js' });
  await page.evaluate((k) => {
    localStorage.clear();
    window.__fetches = [];
    window.fetch = function (url, opts) {
      window.__fetches.push({ url: url, body: JSON.parse(opts.body) });
      return Promise.resolve({
        ok: true,
        json: function () { return Promise.resolve(window.__antwoord || {}); },
      });
    };
    var kassa = window.kassaVerkoop();
    kassa.cartStorageKey = k;
    kassa.$watch = function () {};
    kassa.addToCart({ productId: 1, qty: 2, product: { name: 'Zondagsbrood' }, unitPrice: 5.5, unitPriceExcl: 5.05 });
    kassa.addToCart({ productId: 2, qty: 1, product: { name: 'Speculaas' }, unitPrice: 6.5, unitPriceExcl: 5.96 });
    kassa.addToCart({ productId: 3, qty: 1, product: { name: 'Rochers' }, unitPrice: 4.25, unitPriceExcl: 3.9 });
    window.__kassa = kassa;
  }, KEY);
});

test('procent rekent als de server en gaat als soort + getal mee', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__kassa;
    k.openKorting('handmatig');
    k.kmSnel(10);
    var voorbeeld = k.kmVoorbeeld;
    k.kmToepassen();
    return {
      voorbeeld: voorbeeld,
      bedrag: k.kortingBedrag,
      totaal: k.orderTotal,
      payload: k.metKorting({ lines: [] }),
      tegel: k.kortingTegelAan,
    };
  });
  expect(res.voorbeeld).toContain('2,18');
  expect(res.bedrag).toBeCloseTo(2.18, 2);
  expect(res.totaal).toBeCloseTo(19.57, 2);
  expect(res.payload.korting).toEqual({ soort: 'pct', waarde: '10.00' });
  expect(res.tegel).toBe(false);
});

test('euro boven het mandje wordt afgetopt, ongeldige waarden kunnen niet', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__kassa;
    k.openKorting('handmatig');
    k.kmKies('eur');
    ['5', '0'].forEach(function (c) { k.kmKey(c); });
    var voorbeeld = k.kmVoorbeeld;
    k.kmKies('pct');
    ['1', '5', '0'].forEach(function (c) { k.kmKey(c); });
    var fout = k.kmFout;
    var geldig = k.kmGeldig;
    k.kmKies('eur');
    ['5', '0'].forEach(function (c) { k.kmKey(c); });
    k.kmToepassen();
    return { voorbeeld: voorbeeld, fout: fout, geldig: geldig, totaal: k.orderTotal };
  });
  expect(res.voorbeeld).toContain('hooguit');
  expect(res.fout).toBe('Een korting is hooguit 100%.');
  expect(res.geldig).toBe(false);
  expect(res.totaal).toBe(0);
});

test('code: alleen na "toegepast" in het mandje, en nooit offline in de wachtrij', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__kassa;
    k.openKorting('code');
    k.kcCode = 'testbon1';
    window.__antwoord = { status: 'onbekend', message: 'Deze code kennen we niet of hij is verlopen.' };
    k.kcToepassen();
    await new Promise(function (r) { setTimeout(r, 20); });
    var melding = k.kcMelding;
    var leeg = k.korting;
    window.__antwoord = { status: 'toegepast', code: 'TESTBON1', kind: 'eur', discount: '12.50', applies: true };
    k.kcToepassen();
    await new Promise(function (r) { setTimeout(r, 20); });
    return {
      melding: melding,
      leeg: leeg,
      quoteBody: window.__fetches[0].body,
      totaal: k.orderTotal,
      payload: k.metKorting({}),
      offline: k.kortingMagOffline(),
      label: k.korting.label,
    };
  });
  expect(res.melding).toContain('kennen we niet');
  expect(res.leeg).toBeNull();
  expect(res.quoteBody.code).toBe('TESTBON1');
  expect(res.quoteBody.lines.length).toBe(3);
  expect(res.totaal).toBeCloseTo(9.25, 2);
  expect(res.payload.korting).toEqual({ soort: 'code', code: 'TESTBON1', email: '' });
  expect(res.offline).toBe(false);
  expect(res.label).toBe('Actiekorting TESTBON1');
});

test('kruisje en leeg mandje halen de korting weg', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__kassa;
    k.openKorting('handmatig');
    k.kmKies('eur');
    k.kmKey('2');
    k.kmToepassen();
    var bewaard = localStorage.getItem('kassa_test_korting_cart_korting');
    k.wisKorting();
    return { bewaard: bewaard, na: k.korting, totaal: k.orderTotal, payload: k.metKorting({}) };
  });
  expect(res.bewaard).toContain('"soort":"eur"');
  expect(res.na).toBeNull();
  expect(res.totaal).toBeCloseTo(21.75, 2);
  expect(res.payload.korting).toBeUndefined();
});

test('sats-code: quote vraagt bitcoin, korting telt alleen bij bitcoin', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__kassa;
    k.openKorting('code');
    k.kcCode = 'SATS';
    window.__antwoord = { status: 'toegepast', code: 'SATS', kind: 'sats', discount: '1.87', applies: true };
    k.kcToepassen();
    await new Promise(function (r) { setTimeout(r, 20); });
    var contant = k.orderTotal;
    k.selectedMethod = 'bitcoin';
    var bitcoin = k.orderTotal;
    return {
      body: window.__fetches[0].body,
      contant: contant,
      bitcoin: bitcoin,
      melding: k.korting.melding,
    };
  });
  expect(res.body.payment_method).toBe('bitcoin');
  expect(res.body.price_category).toBeTruthy();
  expect(res.contant).toBeCloseTo(21.75, 2);
  expect(res.bitcoin).toBeCloseTo(19.88, 2);
  expect(res.melding).toContain('bitcoin');
});
