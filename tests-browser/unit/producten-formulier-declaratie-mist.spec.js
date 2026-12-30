// Fixronde F (10 dec 2026): de server geeft bij een eigen declaratietekst die een nieuw allergeen
// mogelijk mist alleen de codes (opslag en services blijven Nederlands); het productformulier
// zet ze om naar de namen in de taal van het scherm (besluit productowner 10 dec, "1a").

const { test, expect } = require('@playwright/test');

test('declaratieMistNamen: codes van de server worden schermnamen', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const namen = await page.evaluate(async () => {
    const { AllergensMixin } = await import('/static/js/products-form/allergens.js');
    const vorm = Object.assign({}, AllergensMixin, {
      allergens: [{ code: 'milk', label: 'Milch' }, { code: 'sesame', label: 'Sesam' }],
      product: { declaratie_mist: ['sesame', 'milk', 'onbekend'] },
    });
    return [vorm.declaratieMistNamen(), Object.assign({}, vorm, { product: {} }).declaratieMistNamen()];
  });
  expect(namen).toEqual([['Sesam', 'Milch', 'onbekend'], []]);
});
