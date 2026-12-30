// Bijvangst poort d21ce270d (10 dec 2026): "eigen tekst" gaf "Ingrediënten bevatten mogelijk:
// Eieren", omdat het zoekwoord "ei" ook in "eigen" zit. Korte zoekwoorden tellen als heel woord.

const { test, expect } = require('@playwright/test');

test('termKomtVoor: ei alleen als heel woord, lange woorden ook in een samenstelling', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const uit = await page.evaluate(async () => {
    const { termKomtVoor } = await import('/static/js/products-form/allergens.js');
    return [
      termKomtVoor('eigen tekst', 'ei'),
      termKomtVoor('meel, ei, zout', 'ei'),
      termKomtVoor('ei', 'ei'),
      termKomtVoor('meel (ei)', 'ei'),
      termKomtVoor('eind', 'ei'),
      termKomtVoor('tarwebloem', 'tarwe'),
      termKomtVoor('eieren', 'eieren'),
    ];
  });
  expect(uit).toEqual([false, true, true, true, false, true, true]);
});
