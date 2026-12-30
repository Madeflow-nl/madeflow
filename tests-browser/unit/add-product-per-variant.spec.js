// Browser-unit-test voor de gedeelde productkiezer (static/js/webshop/_add_product_mixin.js).
//
// "Wijzig bestelling", "Wijzig vaste bestelling" en "Eenmalig toevoegen" voegden
// het hoofdproduct toe, ook als het varianten heeft. Dat is sinds 28 sep 2026 niet
// los te bestellen: de kiezer toont daarom een kaart per variant.

const { test, expect } = require('@playwright/test');

async function laadMixin(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/per_variant.js' });
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
}

test('product met varianten wordt een kaart per variant, zonder prijs valt weg', async ({ page }) => {
  await laadMixin(page);
  const kaarten = await page.evaluate(() => window.perVariantCatalogus([
    { id: 1, name: 'Colombia', price: '10.00', image: 'c.png', categories: [7],
      variants: [
        { id: 11, variant_name: 'Bonen 250 g', price: '11.00' },
        { id: 12, variant_name: 'Bonen 1 kg', price: null },
      ] },
    { id: 2, name: 'Desembrood', price: '4.00', variants: [] },
  ]));
  expect(kaarten).toEqual([
    { id: 11, name: 'Colombia (Bonen 250 g)', price: '11.00', image: 'c.png', categories: [7] },
    { id: 2, name: 'Desembrood', price: '4.00', variants: [] },
  ]);
});

test('klik op een variantkaart voegt het variant-id toe', async ({ page }) => {
  await laadMixin(page);
  const regels = await page.evaluate(() => {
    const m = window.addProductMixin();
    m.lines = [];
    m.catalog = window.perVariantCatalogus([
      { id: 1, name: 'Colombia', price: '10.00', variants: [{ id: 11, variant_name: 'Bonen 250 g', price: '11.00' }] },
    ]);
    m.addProductToLines(11);
    return m.lines.map((l) => [l.product_id, l.name, l.unit_price_eur]);
  });
  expect(regels).toEqual([[11, 'Colombia (Bonen 250 g)', '11.00']]);
});
