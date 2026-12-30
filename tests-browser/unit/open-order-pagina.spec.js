// Open order buiten de checkout (docs/features/checkout-post.md, punt 5): de
// bevestiging wist alleen het mandje van deze order, en "Iets aanpassen" verschijnt
// alleen als deze browser het mandje van deze order heeft.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/open-order-pagina.spec.js

const { test, expect } = require('@playwright/test');

const TOKEN = '11111111-2222-4333-8444-555555555555';
const ANDER = '99999999-2222-4333-8444-555555555555';

async function pagina(page, html, opgeslagen) {
  await page.goto('/');
  await page.evaluate(({ h, t }) => {
    localStorage.clear();
    localStorage.setItem('cart', '[{"product_id":1,"quantity":1}]');
    if (t) localStorage.setItem('open_order', JSON.stringify({ token: t, tijd: Date.now(), mandje: localStorage.getItem('cart') }));
    document.body.innerHTML = h;
  }, { h: html, t: opgeslagen });
  await page.addScriptTag({ url: '/static/js/webshop/open-order-pagina.js' });
}

const BEVESTIGING = (token, betaald) =>
  '<div id="bevestiging-mandje" hidden data-token="' + token + '" data-betaald="' + betaald + '"></div>';
const KNOP = '<button hidden data-open-order-aanpassen data-token="' + TOKEN + '" data-checkout-url="/bestellen/">Iets aanpassen</button>'
  + '<p data-open-order-fout hidden></p>';

test('bevestiging van deze betaalde order: mandje en open order weg', async ({ page }) => {
  await pagina(page, BEVESTIGING(TOKEN, '1'), TOKEN);
  expect(await page.evaluate(() => [localStorage.getItem('cart'), localStorage.getItem('open_order')])).toEqual([null, null]);
});

test('bevestiging, maar intussen iets toegevoegd: alleen het betaalde eraf, open order weg', async ({ page }) => {
  await page.goto('/');
  await page.evaluate((t) => {
    localStorage.clear();
    localStorage.setItem('open_order', JSON.stringify({ token: t, tijd: Date.now(), mandje: '[{"product_id":1,"quantity":1}]' }));
    localStorage.setItem('cart', '[{"product_id":1,"quantity":1},{"product_id":2,"quantity":1}]');
    document.body.innerHTML = '<div id="bevestiging-mandje" hidden data-token="' + t + '" data-betaald="1"></div>';
  }, TOKEN);
  await page.addScriptTag({ url: '/static/js/webshop/cart-expiry.js' });
  await page.addScriptTag({ url: '/static/js/webshop/open-order-pagina.js' });
  expect(await page.evaluate(() => [localStorage.getItem('cart'), localStorage.getItem('open_order')]))
    .toEqual(['[{"product_id":2,"quantity":1}]', null]);
});

test('oude bevestigingslink van een andere order: mandje blijft', async ({ page }) => {
  await pagina(page, BEVESTIGING(ANDER, '1'), TOKEN);
  expect(await page.evaluate(() => localStorage.getItem('cart'))).not.toBeNull();
});

test('bevestiging van een nog niet betaalde order: mandje blijft', async ({ page }) => {
  await pagina(page, BEVESTIGING(TOKEN, ''), TOKEN);
  expect(await page.evaluate(() => localStorage.getItem('cart'))).not.toBeNull();
});

test('knop alleen zichtbaar met het mandje van deze order', async ({ page }) => {
  await pagina(page, KNOP, ANDER);
  expect(await page.locator('[data-open-order-aanpassen]').isHidden()).toBe(true);
  await pagina(page, KNOP, TOKEN);
  expect(await page.locator('[data-open-order-aanpassen]').isVisible()).toBe(true);
});

test('iets aanpassen: vervallen, terug naar de checkout met het mandje', async ({ page }) => {
  await page.route('**/api/open-order/**', (r) => r.fulfill({ json: { toestand: 'vervallen', bevestiging_url: '/bevestiging/x/' } }));
  await page.route('**/bestellen/', (r) => r.fulfill({ contentType: 'text/html', body: '<p>checkout</p>' }));
  await pagina(page, KNOP, TOKEN);
  await page.locator('[data-open-order-aanpassen]').click();
  await page.waitForURL('**/bestellen/');
  expect(await page.evaluate(() => [localStorage.getItem('cart') !== null, localStorage.getItem('open_order')])).toEqual([true, null]);
});

test('iets aanpassen mislukt: melding, knop weer bruikbaar', async ({ page }) => {
  await page.route('**/api/open-order/**', (r) => r.fulfill({ status: 503, json: { error: 'x' } }));
  await pagina(page, KNOP, TOKEN);
  await page.locator('[data-open-order-aanpassen]').click();
  await expect(page.locator('[data-open-order-fout]')).toHaveText('Dat lukte nu niet. Probeer het zo nog eens.');
  expect(await page.locator('[data-open-order-aanpassen]').isEnabled()).toBe(true);
});

test('iets aanpassen mislukt: melding in de paginataal (81T009)', async ({ page }) => {
  await page.route('**/api/open-order/**', (r) => r.fulfill({ status: 503, json: { error: 'x' } }));
  await page.addInitScript(() => {
    window.django = { gettext: (s) => ({ 'Dat lukte nu niet. Probeer het zo nog eens.': 'Das hat gerade nicht geklappt. Versuch es gleich noch einmal.' })[s] || s };
  });
  await pagina(page, KNOP, TOKEN);
  await page.locator('[data-open-order-aanpassen]').click();
  await expect(page.locator('[data-open-order-fout]')).toHaveText('Das hat gerade nicht geklappt. Versuch es gleich noch einmal.');
});
