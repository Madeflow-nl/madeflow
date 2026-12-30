// Browser-unit-test voor batch 49T003: het aantal artikelen in de mandjesbalk met echt
// meervoud in de paginataal (static/js/webshop/cart-availability.js, aantalArtikelen).
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mandjesbalk-talen.spec.js

const { test, expect } = require('@playwright/test');

async function tel(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = {
        ngettext: (een, meer, n) => (n > 1 ? catalogus[1] : catalogus[0]),
      };
    }
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  return page.evaluate(() => [1, 2, 12].map((n) => window.CartAvailability.aantalArtikelen(n)));
}

test('NL zonder catalogus: woordelijk de bestaande vorm', async ({ page }) => {
  expect(await tel(page, null)).toEqual(['1 artikel', '2 artikelen', '12 artikelen']);
});

test('Frans: meervoud uit de catalogus', async ({ page }) => {
  expect(await tel(page, ['%(aantal)s article', '%(aantal)s articles'])).toEqual(
    ['1 article', '2 articles', '12 articles'],
  );
});
