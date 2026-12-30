// Browser-unit-test voor batch 49T008: de korte datum in de checkoutsamenvatting in de
// paginataal (static/js/webshop/calendar-utils.js, formatKortLabelTaal). NL blijft exact
// de bestaande vaste namen ("za 4 okt"); een andere taal komt uit Intl.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-samenvatting-talen.spec.js

const { test, expect } = require('@playwright/test');

async function kort(page, taal) {
  await page.goto('/');
  await page.evaluate((taal) => document.documentElement.setAttribute('lang', taal), taal);
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  return page.evaluate(() => ['2026-10-04', '2026-03-10', '2026-05-16'].map((d) => window.CalendarUtils.formatKortLabelTaal(d)));
}

test('NL: woordelijk de bestaande korte datum', async ({ page }) => {
  expect(await kort(page, 'nl')).toEqual(['zo 4 okt', 'di 10 mrt', 'za 16 mei']);
});

test('EN: dag en maand in het Engels', async ({ page }) => {
  const uit = await kort(page, 'en');
  expect(uit[0]).toContain('Sun');
  expect(uit[0]).toContain('Oct');
  expect(uit.join(' ')).not.toMatch(/\b(okt|mrt|zo|di|za)\b/);
});

test('FR: dag en maand in het Frans', async ({ page }) => {
  const uit = await kort(page, 'fr');
  expect(uit[0]).toContain('dim');
  expect(uit[0]).toContain('oct');
});
