// Browser-unit-test voor recepten per mail (docs/features/digitale-download.md, COMMIT_11):
// de kaart zegt "Gratis", en de verzendregel van het mandje noemt geen pakket.

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/variant-assen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mand-verzending.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

test('kaartprijs van een recept is "Gratis"', async ({ page }) => {
  await laad(page);
  const t = await page.evaluate(() => {
    const c = window.__factories.webshop();
    return [c.kaartPrijs({ id: 1, price: '0.00', is_digitaal: true, variants: [] }),
            c.kaartPrijs({ id: 2, price: '0.00', variants: [] }).replace(/\s/g, ' ')];
  });
  expect(t).toEqual(['Gratis', '€ 0,00']);
});

test('verzendregel bij alleen recepten', async ({ page }) => {
  await laad(page);
  const t = await page.evaluate(() => [
    window.MandVerzending.zinVoor({ digitaal: true }),
    window.MandVerzending.kortVoor({ digitaal: true }, true),
  ]);
  expect(t).toEqual(['Gratis download, per mail', 'Gratis download']);
});

test('een recept telt in het mandje niet op', async ({ page }) => {
  await laad(page);
  const n = await page.evaluate(() => {
    localStorage.setItem('cart', JSON.stringify([
      { cart_key: '1', product_id: 1, name: 'Recept', price: '0.00', quantity: 1, is_digitaal: true },
    ]));
    const c = window.__factories.webshop();
    c.getRemainingCapacity = () => 99;
    c.loadCartQuantities = () => {};
    c.updateCartQty(1, 1);
    return JSON.parse(localStorage.getItem('cart'))[0].quantity;
  });
  expect(n).toBe(1);
});
