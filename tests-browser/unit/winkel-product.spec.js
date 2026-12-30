// "In het mandje" op de productpagina in het webshopjasje (ADR-0016, static/js/webshop/winkel-product.js).
// Nep-pagina met de knop en zakkeuze; de catalogus-API wordt onderschept.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/winkel-product.spec.js

const { test, expect } = require('@playwright/test');

const LENNOX = {
  id: 1, name: 'Lennox', price: '3.75', vat_slug: 'laag',
  variants: [
    { id: 2, variant_name: '1 kg', price: '3.75' },
    { id: 3, variant_name: '5 kg', price: '13.25', availability: { available: 4, sold_out: false } },
    { id: 4, variant_name: '10 kg', price: '24.75', availability: { sold_out: true } },
  ],
};

async function boot(page, opties) {
  const o = Object.assign({ catalogus: [LENNOX], dagEerst: false, gekozen: 3, mandje: [] }, opties || {});
  await page.route('**/api/products/', (route) => route.fulfill({ json: o.catalogus }));
  await page.goto('/');
  await page.evaluate((o) => {
    localStorage.clear();
    localStorage.setItem('cart', JSON.stringify(o.mandje));
    const radio = (id, sleutel) => '<input type="radio" name="gewicht" value="' + sleutel + '" data-variant="' + id + '"' + (id === o.gekozen ? ' checked' : '') + '>';
    document.body.innerHTML =
      '<form data-winkel-keuze>' + radio(2, '1kg') + radio(3, '5kg') + radio(4, '10kg') + '</form>' +
      '<a href="#via-de-link" data-winkel-knop data-product="1"' + (o.dagEerst ? ' data-dag-eerst="1"' : '') + '>In het mandje</a>' +
      '<p data-winkel-melding></p>';
  }, o);
  await page.addScriptTag({ url: '/static/js/webshop/boeking-los.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/winkel-product.js' });
}

async function klik(page) {
  await page.click('[data-winkel-knop]');
  await page.waitForTimeout(150);
  return page.evaluate(() => ({
    cart: JSON.parse(localStorage.getItem('cart') || '[]').map((i) => [i.product_id, i.name, i.quantity]),
    hash: window.location.hash,
    melding: document.querySelector('[data-winkel-melding]').textContent,
  }));
}

test('gekozen zak gaat erin, de klant blijft op de pagina', async ({ page }) => {
  await boot(page);
  const r = await klik(page);
  expect(r.cart).toEqual([[3, 'Lennox (5 kg)', 1]]);
  expect(r.hash).toBe('');
  expect(r.melding).toBe('Lennox (5 kg) zit in je mandje.');
});

test('twee keer klikken telt op in dezelfde regel', async ({ page }) => {
  await boot(page);
  await klik(page);
  const r = await klik(page);
  expect(r.cart).toEqual([[3, 'Lennox (5 kg)', 2]]);
});

test('zak op: niets erin, de link (het paneel) laat de staat zien', async ({ page }) => {
  await boot(page, { gekozen: 4 });
  const r = await klik(page);
  expect(r.cart).toEqual([]);
  expect(r.hash).toBe('#via-de-link');
});

test('product niet in de catalogus: de link', async ({ page }) => {
  await boot(page, { catalogus: [] });
  const r = await klik(page);
  expect(r.cart).toEqual([]);
  expect(r.hash).toBe('#via-de-link');
});

test('vers brood met eerst de dag zonder dagvenster (zakelijk, winkel dicht): de knop blijft een gewone link', async ({ page }) => {
  await boot(page, { dagEerst: true });
  const r = await klik(page);
  expect(r.cart).toEqual([]);
  expect(r.hash).toBe('#via-de-link');
});

test('workshop in het mandje: niet stil niets, maar de link (daar staat de keuze)', async ({ page }) => {
  const workshop = { cart_key: '389:', product_id: 389, name: 'Workshop', quantity: 1, is_boeking: true };
  await boot(page, { mandje: [workshop] });
  const r = await klik(page);
  expect(r.cart).toEqual([[389, 'Workshop', 1]]);
  expect(r.hash).toBe('#via-de-link');
});

test('gekozen zak staat niet in de catalogus: nooit een andere zak, de link', async ({ page }) => {
  const alleen25 = Object.assign({}, LENNOX, { variants: [{ id: 9, variant_name: '25 kg', price: '55.00' }] });
  await boot(page, { catalogus: [alleen25], gekozen: 2 });
  const r = await klik(page);
  expect(r.cart).toEqual([]);
  expect(r.hash).toBe('#via-de-link');
});

test('product met opties of een boeking: de link', async ({ page }) => {
  await boot(page, { catalogus: [Object.assign({}, LENNOX, { options: [{ id: 9 }] })] });
  expect((await klik(page)).hash).toBe('#via-de-link');
});
