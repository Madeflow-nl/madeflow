// Browser-unit-test voor de gedeelde productkiezer (static/js/webshop/_add_product_mixin.js).
//
// De kiezer volgde de deur die de klant eerder in de winkel koos: na "thuis laten
// bezorgen" stonden brood en zoetwaren niet meer in de kiezer van een afhaalbestelling
// (klantmelding 23 nov 2026). De kiezer stuurt nu zelf mee hoe de bestelling geleverd wordt.
// Het wijzigscherm stuurt bij de producten ook de bestelling mee, zodat de kiezer de prijs
// toont die de server voor die bestelling rekent (26 nov 2026); de losse kiezer doet dat niet.

const { test, expect } = require('@playwright/test');

async function gevraagd(page, opzet) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await page.addScriptTag({ url: '/static/js/webshop/per_variant.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/order_edit.js' });
  return page.evaluate((code) => {
    const urls = [];
    window.fetch = (url) => { urls.push(url); return Promise.resolve({ json: () => [] }); };
    const m = new Function('return ' + code)();
    m.loadCatalog();
    return urls;
  }, opzet);
}

test('kiezer vraagt standaard de catalogus voor ophalen', async ({ page }) => {
  expect(await gevraagd(page, 'window.addProductMixin()'))
    .toEqual(['/api/products/?deur=ophalen', '/api/categories/?deur=ophalen']);
});

test('wijzigscherm van een afhaalbestelling vraagt ophalen', async ({ page }) => {
  expect(await gevraagd(page, "window.orderEdit(1, '2026-11-28', 1, [], 'mollie', false)"))
    .toEqual(['/api/products/?deur=ophalen&bestelling=1', '/api/categories/?deur=ophalen']);
});

test('wijzigscherm van een postbestelling vraagt post', async ({ page }) => {
  expect(await gevraagd(page, "window.orderEdit(1, '2026-11-28', null, [], 'mollie', true)"))
    .toEqual(['/api/products/?deur=post&bestelling=1', '/api/categories/?deur=post']);
});
