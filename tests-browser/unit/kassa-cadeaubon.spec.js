// Browser-unit-test: cadeaubon inwisselen aan de kassa (static/js/kassa/cadeaubon.js,
// PLAN_KASSA_CADEAUBON). Het scherm rekent alleen voor de weergave; de server bewaakt saldo
// en bedrag. De payload draagt de code en het bedrag, nooit het saldo.

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/cadeaubon.js' });
  await page.evaluate(() => {
    window.__posts = [];
    window.__antwoorden = {};
    window.__toasts = [];
    window.showToast = function (soort, tekst) { window.__toasts.push([soort, tekst]); };
    var k = window.kassaCadeaubonMixin();
    // De stukken van het kassascherm waar de mixin op leunt.
    k.zaalActief = null;
    k.orderTotal = 18.5;
    k.orderLines = [{ id: 1 }];
    k.zaalBezig = false; k.rekBezig = false; k.paying = false;
    k.tafelBetaaltAl = function () { return false; };
    k.zaalBedrag = function (b) { return '€ ' + parseFloat(b).toFixed(2).replace('.', ','); };
    k._errText = function (d) { return d && d.detail; };
    k._postZaal = function (url, body) {
      window.__posts.push({ url: url, body: body });
      var a = window.__antwoorden[url] || { ok: true, data: {} };
      return Promise.resolve(a);
    };
    k._openBalie = function () {
      window.__posts.push({ url: 'balie' });
      k.zaalActief = { id: 7, bedrag: '18.50', naam: 'Balie 14:32' };
      return Promise.resolve(true);
    };
    k._deelBinnen = function (rest) { window.__rest = rest; };
    k.rekTerug = function () {}; k.laadZaal = function () { return Promise.resolve(); };
    k.sluitKorting = function () { window.__kortingDicht = true; };
    window.__k = k;
  });
});

test('bon dekt alles: betaal het hele bedrag, de rest blijft op de bon', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '25.00', bon: '4HTD', geldig_tot: null } };
    k.openCadeaubon();
    k.bonCode = '7k2m-9xqp-4htd';
    await k.bonZoek();
    return {
      open: k.bonOpen, gevonden: k.bonGevonden(), dektAlles: k.bonDektAlles(),
      knop: k.bonKnopTekst(), uitleg: k.bonUitleg(), post: window.__posts[0],
    };
  });
  expect(res.open).toBe(true);
  expect(res.gevonden).toBe(true);
  expect(res.dektAlles).toBe(true);
  expect(res.knop).toContain('18,50');
  expect(res.uitleg).toContain('6,50');
  expect(res.post).toEqual({ url: '/api/cadeaubon/saldo/', body: { code: '7K2M-9XQP-4HTD' } });
});

test('bon dekt een deel: de bon gaat leeg en de rest blijft te betalen', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '10.00', bon: '8VYA' } };
    k.openCadeaubon();
    k.bonCode = 'R3WN-6GJC-8VYA';
    await k.bonZoek();
    return { dektAlles: k.bonDektAlles(), knop: k.bonKnopTekst(), uitleg: k.bonUitleg() };
  });
  expect(res.dektAlles).toBe(false);
  expect(res.knop).toContain('10,00');
  expect(res.uitleg).toContain('8,50');
});

test('aan de toonbank opent betalen eerst een balierekening en wisselt daarop in', async ({ page }) => {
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
    return { posts: window.__posts.slice(1), rest: window.__rest, open: k.bonOpen };
  });
  expect(res.posts[0]).toEqual({ url: 'balie' });
  expect(res.posts[1]).toEqual({
    url: '/api/cadeaubon/inwisselen/',
    body: { table_id: 7, code: 'R3WN-6GJC-8VYA', amount: '10.00' },
  });
  expect(res.rest).toBe('8.50');
  expect(res.open).toBe(false);
});

test('een gekozen deel uit het venster Splitsen is het bedrag, hooguit het saldo', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '25.00', bon: '4HTD' } };
    k.openCadeaubon('5.00');
    k.bonCode = '7K2M-9XQP-4HTD';
    await k.bonZoek();
    return { bedrag: k.bonBedrag(), dektAlles: k.bonDektAlles() };
  });
  expect(res.bedrag).toBe(500);
  expect(res.dektAlles).toBe(false);
});

test('een bon die niet kan toont de zin van de server en blijft open', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: false, data: { detail: 'Deze bon is leeg.' } };
    k.openCadeaubon();
    k.bonCode = '7K2M-9XQP-4HTD';
    await k.bonZoek();
    return { open: k.bonOpen, melding: k.bonMelding, gevonden: k.bonGevonden() };
  });
  expect(res).toEqual({ open: true, melding: 'Deze bon is leeg.', gevonden: false });
});

test('zonder verbinding gaat het venster niet open', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__k;
    k.bonOnline = function () { return false; };
    k.openCadeaubon();
    return { open: k.bonOpen, toast: window.__toasts[0] };
  });
  expect(res.open).toBe(false);
  expect(res.toast[0]).toBe('error');
});

test('een boncode uit het actiecodeveld opent het bonvenster met de code ingevuld', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__antwoorden['/api/cadeaubon/saldo/'] = { ok: true, data: { saldo: '25.00', bon: '4HTD' } };
    await k.openCadeaubonMetCode('7K2M-9XQP-4HTD');
    return { open: k.bonOpen, code: k.bonCode, gevonden: k.bonGevonden(), dicht: window.__kortingDicht };
  });
  expect(res).toEqual({ open: true, code: '7K2M-9XQP-4HTD', gevonden: true, dicht: true });
});

test('na een verkoop met een cadeaubon toont het scherm de code', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    var merk = document.createElement('span');
    merk.id = 'k-cadeaubon-aan';
    document.body.appendChild(merk);
    window.__urls = [];
    window.fetch = function (url) {
      window.__urls.push(url);
      return Promise.resolve({
        ok: true,
        json: function () {
          return Promise.resolve({ bonnen: [{ code: '7K2M-9XQP-4HTD', bedrag: '25.00', geldig_tot: null }] });
        },
      });
    };
    await k.bonToonVerkocht(41);
    var open = k.bonVerkocht.length;
    k.sluitBonVerkocht();
    return { urls: window.__urls, open: open, dicht: k.bonVerkocht.length };
  });
  expect(res.urls).toEqual(['/api/cadeaubon/verkocht/?order_id=41']);
  expect(res.open).toBe(1);
  expect(res.dicht).toBe(0);
});

test('zonder cadeaubonnen vraagt het scherm na een verkoop niets op', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    window.__urls = [];
    window.fetch = function (url) { window.__urls.push(url); return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } }); };
    await k.bonToonVerkocht(41);
    return window.__urls.length;
  });
  expect(res).toBe(0);
});

test('een cadeaubon in het mandje wordt herkend, als product en als vrije-verkoopknop', async ({ page }) => {
  const res = await page.evaluate(() => {
    var k = window.__k;
    var el = document.createElement('script');
    el.type = 'application/json';
    el.id = 'kassa-cadeaubon-regels';
    el.textContent = JSON.stringify({ producten: [7], knoppen: [3] });
    document.body.appendChild(el);
    k.orderLines = [{ productId: 1 }];
    var zonder = k.bonInMandje();
    k.orderLines = [{ productId: 1 }, { productId: 7 }];
    var product = k.bonInMandje();
    k.orderLines = [{ productId: null, presetId: 3 }];
    var knop = k.bonInMandje();
    return { zonder: zonder, product: product, knop: knop, euro: k.bonEuroTekst('25.00') };
  });
  expect(res).toEqual({ zonder: false, product: true, knop: true, euro: '€ 25,00' });
});

test('vanuit Geschiedenis meldt het scherm als er geen cadeaubon te tonen is', async ({ page }) => {
  const res = await page.evaluate(async () => {
    var k = window.__k;
    var merk = document.createElement('span');
    merk.id = 'k-cadeaubon-aan';
    document.body.appendChild(merk);
    window.fetch = function () {
      return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ bonnen: [] }); } });
    };
    await k.bonToonVerkocht(41, true);
    return { open: k.bonVerkocht.length, toast: window.__toasts[0] && window.__toasts[0][0] };
  });
  expect(res).toEqual({ open: 0, toast: 'error' });
});
