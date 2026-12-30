// Browser-unit-test voor ?categorie=<slug> in de rasterweergave van de webshop
// (static/js/webshop/products-page.js, handleCategoryDeepLink).
//
// Een link als /assortiment/?categorie=tiramisu-bestellen opent meteen die categorie,
// net als in de rijenweergave. Een onbekende slug laat "Alles" staan.

const { test, expect } = require('@playwright/test');

async function makeWebshop(page, zoek) {
  await page.goto('/' + zoek);
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

const CATEGORIEEN = [
  { id: 1, name: 'IJs', slug: 'ijs', display_order: 0 },
  { id: 8, name: 'Tiramisu bestellen', slug: 'tiramisu-bestellen', display_order: 7 },
];

test('?categorie=<slug> opent die categorie', async ({ page }) => {
  await makeWebshop(page, '?categorie=tiramisu-bestellen');
  const gekozen = await page.evaluate((cats) => {
    const c = window.__factories.webshop();
    c.categories = cats;
    c.handleCategoryDeepLink();
    return c.selectedCategory;
  }, CATEGORIEEN);
  expect(gekozen).toBe(8);
});

test('onbekende slug laat Alles staan', async ({ page }) => {
  await makeWebshop(page, '?categorie=bestaat-niet');
  const gekozen = await page.evaluate((cats) => {
    const c = window.__factories.webshop();
    c.categories = cats;
    c.handleCategoryDeepLink();
    return c.selectedCategory;
  }, CATEGORIEEN);
  expect(gekozen).toBeNull();
});
