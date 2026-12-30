// Mand op de productpagina bij post (docs/features/verzenden-per-post.md, COMMIT_15b):
// $store.verzending volgt de quote van de server bij elke mandwijziging.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mand-verzending.spec.js

const { test, expect } = require('@playwright/test');

async function boot(page, antwoord, requests) {
  await page.route('**/api/verzendquote/**', async (r) => {
    requests.push(r.request().postDataJSON());
    const res = antwoord(requests.length);
    if (res.status) return r.fulfill({ status: res.status, json: {} });
    return r.fulfill({ json: res });
  });
  await page.goto('/');
  await page.evaluate(() => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, name: 'Koffie', price: '10.75', quantity: 2 }]));
    document.body.innerHTML = '<div x-data><span id="zin" x-text="$store.verzending.zin"></span></div>';
  });
  await page.addScriptTag({ url: '/static/js/webshop/mand-verzending.js' });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
}

const BRIEF = { soort: 'brievenbuspakje', prijs: '3.95', gratis: false, reden: 'Past door de brievenbus', past_door_brievenbus: true, nog_tot_gratis: '53.50' };
const PAKKET = { soort: 'pakket', prijs: '7.95', gratis: false, reden: 'Te veel voor de brievenbus', past_door_brievenbus: false, nog_tot_gratis: '43.00' };

test('mand toont de verzending uit de quote en volgt wijzigingen', async ({ page }) => {
  const requests = [];
  await boot(page, (n) => (n === 1 ? BRIEF : PAKKET), requests);
  await expect(page.locator('#zin')).toHaveText(/Per post als brievenbuspakje: €\s?3,95/);
  await page.evaluate(() => {
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, name: 'Koffie', price: '10.75', quantity: 3 }]));
    window.dispatchEvent(new CustomEvent('cart-updated'));
    window.dispatchEvent(new CustomEvent('cart-updated'));
  });
  await expect(page.locator('#zin')).toHaveText(/Per post als pakket: €\s?7,95/);
  expect(requests.length).toBe(2);
  expect(requests[1].lines).toEqual([{ product_id: 1, quantity: 3 }]);
});

test('quote faalt: geen bedrag, fout-vlag', async ({ page }) => {
  await boot(page, () => ({ status: 403 }), []);
  await expect.poll(() => page.evaluate(() => Alpine.store('verzending').fout)).toBe(true);
  await expect(page.locator('#zin')).toHaveText('');
});

test('korte balktekst: pakket, drempel, gratis en zonder ophalen', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/mand-verzending.js' });
  const uit = await page.evaluate(([b, p]) => {
    const k = window.MandVerzending.kortVoor;
    return [
      k(Object.assign({}, p, { nog_tot_gratis: null }), true),
      k(Object.assign({}, p, { nog_tot_gratis: null }), false),
      k(b, true),
      k(Object.assign({}, b, { gratis: true }), true),
      k(null, true),
    ];
  }, [BRIEF, PAKKET]);
  expect(uit.map((t) => t.replace(/ /g, ' '))).toEqual([
    'Pakket € 7,95 · ophalen is gratis',
    'Pakket € 7,95',
    'Brievenbuspakje € 3,95 · nog € 53,50 tot gratis',
    'Je krijgt gratis verzending',
    '',
  ]);
});

test('meer pakketten op gewicht: aantal x prijs per pakket, kort met aantal', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/mand-verzending.js' });
  const drie = Object.assign({}, PAKKET, { prijs: '26.85', pakketten: 3, prijs_per_pakket: '8.95', nog_tot_gratis: null });
  const een = Object.assign({}, PAKKET, { pakketten: 1, prijs_per_pakket: '7.95', nog_tot_gratis: null });
  const uit = await page.evaluate(([d, e]) => {
    const m = window.MandVerzending;
    return [m.zinVoor(d), m.kortVoor(d, false), m.zinVoor(e), m.kortVoor(e, false)];
  }, [drie, een]);
  expect(uit.map((t) => t.replace(/\u00a0/g, ' '))).toEqual([
    'Per post in 3 pakketten: 3 × € 8,95 = € 26,85',
    '3 pakketten € 26,85',
    'Per post als pakket: € 7,95',
    'Pakket € 7,95',
  ]);
});
