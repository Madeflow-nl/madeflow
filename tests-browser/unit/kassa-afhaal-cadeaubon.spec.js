// Browser-unit-test: cadeaubon bij Afhalen (static/js/kassa/afhaal_cadeaubon.js, COMMIT_11 van
// PLAN_KASSA_CADEAUBON). Zelfde venster als de toonbank; de haken sturen order_id mee in plaats
// van een tafel, en een bon die alles dekt rondt de afhaalbestelling af.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cadeaubon.js' });
  await page.addScriptTag({ url: '/static/js/kassa/afhaal_cadeaubon.js' });
  await page.evaluate(() => {
    window.__posts = [];
    window.__antwoorden = {};
    window.__toasts = [];
    window.showToast = function (soort, tekst) { window.__toasts.push([soort, tekst]); };
    var k = {};
    Object.defineProperties(k, Object.getOwnPropertyDescriptors(window.kassaCadeaubonMixin()));
    Object.defineProperties(k, Object.getOwnPropertyDescriptors(window.kassaAfhaalCadeaubonMixin()));
    // De stukken van het afhaalscherm waar de adapter op leunt.
    k.openOrder = { id: 42, total: '18.50' };
    k.busy = false;
    k.saldo = function (o) { return parseFloat(o.total); };
    k.euro = function (b) { return '€ ' + parseFloat(b).toFixed(2).replace('.', ','); };
    k.zaalBedrag = function (b) { return k.euro(b); };
    k._csrf = function () { return 'x'; };
    k._errText = function (d) { return d && d.detail; };
    k._removeSoon = function (id) { window.__weg = id; };
    k.deelBinnen = function () { window.__deel = true; };
    k._bonPost = function (url, body) {
      window.__posts.push({ url: url, body: body });
      return Promise.resolve(window.__antwoorden[url] || { ok: true, data: {} });
    };
    window.__k = k;
  });
});

test('bij afhalen vraagt het saldo met order_id en dekt de bon het openstaande bedrag', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '25.00', bon: '4HTD' } };
    k.openCadeaubon();
    k.bonCode = '7k2m-9xqp-4htd';
    await k.bonZoek();
    return { open: k.bonOpen, dektAlles: k.bonDektAlles(), post: window.__posts[0] };
  });
  expect(res.open).toBe(true);
  expect(res.dektAlles).toBe(true);
  expect(res.post).toEqual({ url: '/api/cadeaubon/saldo/', body: { code: '7K2M-9XQP-4HTD', order_id: 42 } });
});

test('alles met de bon: inwisselen op de afhaalbestelling en de kaart is klaar', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '25.00', bon: '4HTD' } };
    window.__antwoorden['/api/cadeaubon/inwisselen/'] = {
      ok: true, data: { klaar: true, openstaand: '0.00', bon_saldo: '6.50', bon: '4HTD' },
    };
    k.openCadeaubon();
    k.bonCode = '7K2M-9XQP-4HTD';
    await k.bonZoek();
    await k.bonBetaal();
    return { post: window.__posts[1], step: k.step, weg: window.__weg, open: k.bonOpen, toast: window.__toasts[0] };
  });
  expect(res.post).toEqual({
    url: '/api/cadeaubon/inwisselen/', body: { order_id: 42, code: '7K2M-9XQP-4HTD', amount: '18.50' },
  });
  expect(res.step).toBe('done');
  expect(res.weg).toBe(42);
  expect(res.open).toBe(false);
  expect(res.toast[1]).toContain('6,50');
});

test('een deel met de bon: de kaart blijft open met de rest', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '10.00', bon: '8VYA' } };
    window.__antwoorden['/api/cadeaubon/inwisselen/'] = {
      ok: true, data: { klaar: false, openstaand: '8.50', bon_saldo: '0.00', bon: '8VYA' },
    };
    k.openCadeaubon();
    k.bonCode = 'R3WN-6GJC-8VYA';
    await k.bonZoek();
    await k.bonBetaal();
    return { bedrag: window.__posts[1].body.amount, deel: window.__deel, step: k.step };
  });
  expect(res.bedrag).toBe('10.00');
  expect(res.deel).toBe(true);
  expect(res.step).toBeUndefined();
});

test('zonder open afhaalbestelling of tijdens een betaling gaat het venster niet open', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__k;
    k.busy = true;
    k.openCadeaubon();
    var tijdensBetaling = k.bonOpen;
    k.busy = false;
    k.openOrder = null;
    k.openCadeaubon();
    return { tijdensBetaling: tijdensBetaling, zonderOrder: k.bonOpen };
  });
  expect(res.tijdensBetaling).toBe(false);
  expect(res.zonderOrder).toBe(false);
});
