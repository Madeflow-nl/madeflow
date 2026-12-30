// Browser-unit-test voor de prijsweergave van de gedeelde productkiezer
// (static/js/webshop/_add_product_mixin.js, methode euro).
//
// De kiezer van Eenmalig toevoegen en het wijzigscherm van Mijn bestellingen
// toonden "€ 5.00" met een punt (E2E 30 sep 2026); NL-only wil een komma.

const { test, expect } = require('@playwright/test');

test('euro() geeft een NL-bedrag met komma, leeg telt als nul', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  const uit = await page.evaluate(() => {
    const m = window.addProductMixin();
    return [m.euro('5.00'), m.euro(7), m.euro('10.9'), m.euro(null), m.euro('')];
  });
  expect(uit).toEqual(['€ 5,00', '€ 7,00', '€ 10,90', '€ 0,00', '€ 0,00']);
});
