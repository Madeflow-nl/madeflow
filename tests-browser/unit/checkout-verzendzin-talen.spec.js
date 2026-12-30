// Browser-unit-test voor batch 81T004: de verzendzin in de checkout (static/js/webshop/
// checkout-verzenden.js) is een hele zin met de dag in de paginataal. NL blijft woordelijk
// gelijk, ook zonder catalogus.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-verzendzin-talen.spec.js

const { test, expect } = require('@playwright/test');

const CATALOGI = {
  en: { 'We versturen %(dag)s.': 'We ship on %(dag)s.' },
  fr: { 'We versturen %(dag)s.': 'Nous expédions le %(dag)s.' },
};

async function zin(page, taal, catalogus, datum) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-verzenden.js' });
  return page.evaluate((d) => {
    const doel = {};
    window.CheckoutVerzenden.extend(doel);
    doel.shipDate = d;
    return doel.verzendZin;
  }, datum);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  expect(await zin(page, 'nl', null, '2026-10-08')).toBe('We versturen donderdag 8 oktober.');
  expect(await zin(page, 'nl', null, 'onzin')).toBe('');
});

test('Engels en Frans: hele zin met de dag in de paginataal', async ({ page }) => {
  expect(await zin(page, 'en', CATALOGI.en, '2026-10-08')).toBe('We ship on Thursday 8 October.');
  expect(await zin(page, 'fr', CATALOGI.fr, '2026-10-08')).toBe('Nous expédions le jeudi 8 octobre.');
});
