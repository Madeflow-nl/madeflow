// Browser-unit-test voor het openstaande bedrag in static/js/accounts-list.js (NL-23c).
//
// formatOutstanding geeft dezelfde tekst als het templatefilter `bedrag`, via de gedeelde hulp
// static/js/backoffice/bedrag.js (die base.html voor elk backoffice-scherm laadt).
// Alpine en de lijstbesturing zijn hier minimale stubs.

const { test, expect } = require('@playwright/test');

async function openstaand(page, lang) {
  await page.goto('/');
  await page.evaluate((lang) => {
    document.documentElement.setAttribute('lang', lang);
    window.loadWeetje = () => Promise.resolve(null);
    window.createListController = () => ({ items: [] });
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, lang);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/accounts-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(() => {
    const l = window.__lijst();
    return ['1128.55', '-1128.55', '12.5', 1234567.8, '0.00', '', null].map((v) => l.formatOutstanding(v));
  });
}

test('NL: openstaand met duizendpunt, minteken vooraan, streepje bij nul', async ({ page }) => {
  expect(await openstaand(page, 'nl')).toEqual([
    '€ 1.128,55', '-€ 1.128,55', '€ 12,50', '€ 1.234.567,80', '\u2014', '\u2014', '\u2014',
  ]);
});

test('DE: openstaand volgt de paginataal', async ({ page }) => {
  expect((await openstaand(page, 'de')).slice(0, 3)).toEqual(['1.128,55\u00a0€', '-1.128,55\u00a0€', '12,50\u00a0€']);
});
