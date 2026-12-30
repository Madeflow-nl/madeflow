// Melding boven het mandje als een dagwissel iets weghaalt (docs/features/uitverkocht-duidelijk.md, B).
// Laadt mandje-gekort.js met Alpine en speelt de events na die datumbalk en productpagina sturen.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mandje-gekort.spec.js

const { test, expect } = require('@playwright/test');

const PAIN = { product_id: 7, cart_key: '7', name: 'Pain aux Ceréalés', quantity: 2 };
const ZONDAG = { product_id: 8, cart_key: '8', name: 'Zondagsbrood', quantity: 3 };

async function boot(page, url, opties) {
  await page.goto(url || '/');
  await page.evaluate((o) => {
    // Paginataal zoals base.html hem zet (49T029); de nep-catalogus vóór de scripts.
    document.documentElement.setAttribute('lang', o.taal || 'nl');
    if (o.catalogus) window.django = { gettext: (s) => o.catalogus[s] || s };
    localStorage.clear(); document.body.innerHTML = '<div x-data></div>';
  }, opties || {});
  await page.addScriptTag({ url: '/static/js/webshop/mandje-gekort.js' });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.store('mandjeGekort'));
}

function wissel(page, dag) {
  return page.evaluate((d) => window.dispatchEvent(new CustomEvent('date-changed', { detail: { date: d } })), dag);
}

function meld(page, voor, na) {
  return page.evaluate(([v, n]) => window.MandjeGekort.meld(v, n), [voor, na]);
}

function staat(page) {
  return page.evaluate(() => {
    const s = Alpine.store('mandjeGekort');
    return { zinnen: s.zinnen.slice(), terug: s.terugTekst };
  });
}

test('product eruit en aantal minder: twee zinnen, terug naar de vorige dag', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN, ZONDAG], [Object.assign({}, ZONDAG, { quantity: 1 })]);
  expect(await staat(page)).toEqual({
    zinnen: [
      'Op vrijdag 9 oktober is Pain aux Ceréalés op. We hebben het uit je mandje gehaald.',
      'Op vrijdag 9 oktober is er nog 1 Zondagsbrood. We hebben je aantal aangepast.',
    ],
    terug: 'Toch liever zaterdag 10 oktober',
  });
});

test('"Toch liever" zet het mandje terug en vraagt de vorige dag', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await page.evaluate(() => {
    window.__gevraagd = [];
    window.addEventListener('kies-dag', (e) => window.__gevraagd.push(e.detail.date));
  });
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN], []);
  await page.evaluate(() => Alpine.store('mandjeGekort').terug());
  const r = await page.evaluate(() => ({ mandje: JSON.parse(localStorage.getItem('cart')), gevraagd: window.__gevraagd }));
  expect(r.mandje.map((i) => i.product_id + ':' + i.quantity)).toEqual(['7:2']);
  expect(r.gevraagd).toEqual(['2026-10-10']);
  expect((await staat(page)).zinnen).toEqual([]);
});

test('eerste dagkeuze (geen vorige dag): melding zonder terugknop', async ({ page }) => {
  await boot(page);
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN], []);
  const s = await staat(page);
  expect(s.zinnen.length).toBe(1);
  expect(s.terug).toBe('');
});

test('niets gekort: geen melding; een nieuwe dag wist een oude melding', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN], [PAIN]);
  expect((await staat(page)).zinnen).toEqual([]);
  await meld(page, [PAIN], []);
  expect((await staat(page)).zinnen.length).toBe(1);
  await wissel(page, '2026-10-11');
  expect((await staat(page)).zinnen).toEqual([]);
});

test('zelfde dag opnieuw (locatiewissel): geen terugknop naar een oudere dag', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await wissel(page, '2026-10-09');
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN], []);
  expect((await staat(page)).terug).toBe('');
});

test('niets gekort maar de dag is vol voor dit mandje (samen te veel): algemene zin met terugknop', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.evaluate(() => CartAvailability.markeerVolleDagen(
    { availableDates: [], closedDates: [] }, { vol_voor_mandje: ['2026-10-09'], voorstel_dag: '2026-10-10' }, true));
  await wissel(page, '2026-10-09');
  await page.evaluate((m) => window.MandjeGekort.meldVol(m), [PAIN, ZONDAG]);
  const s = await staat(page);
  expect(s).toEqual({
    zinnen: ['Op vrijdag 9 oktober is niet alles uit je mandje meer te krijgen. Bij afrekenen zie je wat er kan.'],
    terug: 'Toch liever zaterdag 10 oktober',
  });
  expect(s.zinnen.join(' ')).not.toMatch(/deeg|kg|kilo|bak/);
  // Een dag die wel past: geen melding.
  await wissel(page, '2026-10-10');
  await page.evaluate((m) => window.MandjeGekort.meldVol(m), [PAIN]);
  expect((await staat(page)).zinnen).toEqual([]);
});

test('"Toch liever" na meldVol: alleen de dag terug, het mandje blijft zoals het is', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  const nu = [Object.assign({}, PAIN, { quantity: 4, max_available: 20 }), Object.assign({}, ZONDAG, { quantity: 4, max_available: 20 })];
  await page.evaluate((m) => {
    CartAvailability.markeerVolleDagen({ availableDates: [], closedDates: [] },
      { vol_voor_mandje: ['2026-10-09'], voorstel_dag: '2026-10-10' }, true);
    window.__gevraagd = [];
    window.addEventListener('kies-dag', (e) => window.__gevraagd.push(e.detail.date));
    // De productpagina gaf de kopie met de grens van de volle dag mee.
    localStorage.setItem('cart', JSON.stringify(m));
  }, nu);
  await wissel(page, '2026-10-09');
  await page.evaluate((m) => window.MandjeGekort.meldVol(m.map((i) => Object.assign({}, i, { max_available: 5 }))), nu);
  await page.evaluate(() => {
    const m = JSON.parse(localStorage.getItem('cart'));
    m.push({ product_id: 9, cart_key: '9', name: 'Krentenbol', quantity: 1 });
    localStorage.setItem('cart', JSON.stringify(m));
    Alpine.store('mandjeGekort').terug();
  });
  const r = await page.evaluate(() => ({ mandje: JSON.parse(localStorage.getItem('cart')), gevraagd: window.__gevraagd }));
  expect(r.mandje.map((i) => i.product_id + ':' + i.quantity + ':' + (i.max_available || '-'))).toEqual(['7:4:20', '8:4:20', '9:1:-']);
  expect(r.gevraagd).toEqual(['2026-10-10']);
});

test('"Toch liever" na korten: gekorte regels terug, later toegevoegd product blijft', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await wissel(page, '2026-10-09');
  const voor = [Object.assign({}, PAIN, { max_available: 20 }), Object.assign({}, ZONDAG, { max_available: 20 })];
  const na = [Object.assign({}, ZONDAG, { quantity: 1, max_available: 1 })];
  await page.evaluate(([v, n]) => {
    localStorage.setItem('cart', JSON.stringify(n));
    window.MandjeGekort.meld(v, n);
    const m = JSON.parse(localStorage.getItem('cart'));
    m.push({ product_id: 9, cart_key: '9', name: 'Krentenbol', quantity: 1 });
    localStorage.setItem('cart', JSON.stringify(m));
    Alpine.store('mandjeGekort').terug();
  }, [voor, na]);
  const mandje = await page.evaluate(() => JSON.parse(localStorage.getItem('cart')));
  expect(mandje.map((i) => i.product_id + ':' + i.quantity + ':' + (i.max_available || '-'))).toEqual(['8:3:20', '9:1:-', '7:2:20']);
});

test('"Toch liever" na korten: een niet-gekorte regel die de klant daarna weghaalt of verlaagt, blijft zo', async ({ page }) => {
  await boot(page, '/?date=2026-10-10');
  await wissel(page, '2026-10-09');
  const krent = { product_id: 9, cart_key: '9', name: 'Krentenbol', quantity: 4 };
  const voor = [PAIN, ZONDAG, krent];
  const na = [PAIN, Object.assign({}, ZONDAG, { quantity: 1 }), krent];
  await page.evaluate(([v, n]) => {
    localStorage.setItem('cart', JSON.stringify(n));
    window.MandjeGekort.meld(v, n);
    const m = JSON.parse(localStorage.getItem('cart'))
      .filter((i) => i.product_id !== 7)
      .map((i) => (i.product_id === 9 ? Object.assign({}, i, { quantity: 2 }) : i));
    localStorage.setItem('cart', JSON.stringify(m));
    Alpine.store('mandjeGekort').terug();
  }, [voor, na]);
  const mandje = await page.evaluate(() => JSON.parse(localStorage.getItem('cart')));
  expect(mandje.map((i) => i.product_id + ':' + i.quantity)).toEqual(['8:3', '9:2']);
});

test('productlink voor een dag zonder dat product: zin met de dagen waarop het wel kan', async ({ page }) => {
  await boot(page, '/?date=2026-11-10');
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.evaluate(() => window.MandjeGekort.nietOpDag({ id: 7, name: 'Masteluin', available_days: [5, 6] }));
  const s = await staat(page);
  expect(s.terug).toBe('');
  expect(s.zinnen.length).toBe(1);
  expect(s.zinnen[0]).toMatch(/^Masteluin is er niet op dinsdag 10 november\. Je kunt het bestellen voor .+\.$/);
});

test('productlink zonder bekende dagen of zonder dag in de url: kale zin of niets', async ({ page }) => {
  await boot(page, '/?date=2026-11-10');
  await page.evaluate(() => window.MandjeGekort.nietOpDag({ id: 7, name: 'Masteluin', available_days: [] }));
  expect((await staat(page)).zinnen).toEqual(['Masteluin is er niet op dinsdag 10 november. Kies een andere dag.']);
  await boot(page, '/');
  await page.evaluate(() => window.MandjeGekort.nietOpDag({ id: 7, name: 'Masteluin', available_days: [5] }));
  expect((await staat(page)).zinnen).toEqual([]);
  await page.evaluate(() => window.MandjeGekort.nietOpDag(undefined));
  expect((await staat(page)).zinnen).toEqual([]);
});

test('paginataal DE: hele zinnen uit de catalogus, dag via Intl', async ({ page }) => {
  const catalogus = {
    'Op %(dag)s is %(naam)s op. We hebben het uit je mandje gehaald.':
      '%(naam)s ist am %(dag)s ausverkauft. Wir haben es aus deinem Warenkorb genommen.',
    'Toch liever %(dag)s': 'Doch lieber %(dag)s',
  };
  await boot(page, '/?date=2026-10-10', { taal: 'de', catalogus: catalogus });
  await wissel(page, '2026-10-09');
  await meld(page, [PAIN], []);
  expect(await staat(page)).toEqual({
    zinnen: ['Pain aux Ceréalés ist am Freitag, 9. Oktober ausverkauft. Wir haben es aus deinem Warenkorb genommen.'],
    terug: 'Doch lieber Samstag, 10. Oktober',
  });
});

test('zonder dag in de url: zin met "deze dag", NL woordelijk', async ({ page }) => {
  await boot(page, '/');
  await meld(page, [PAIN], []);
  expect((await staat(page)).zinnen).toEqual(['Op deze dag is Pain aux Ceréalés op. We hebben het uit je mandje gehaald.']);
});
