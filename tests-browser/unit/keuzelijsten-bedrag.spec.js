// Browser-unit-test voor de meerprijs in static/js/keuzelijsten.js (NL-23e).
//
// keuzeLabel toont de meerprijs van een keuze als bedrag, via de gedeelde hulp
// static/js/backoffice/bedrag.js (die base.html voor elk backoffice-scherm laadt). Een meerprijs
// houdt zijn plusteken; een minprijs heeft het minteken van de hulp.

const { test, expect } = require('@playwright/test');

async function labels(page, lang) {
  await page.goto('/');
  await page.evaluate((lang) => document.documentElement.setAttribute('lang', lang), lang);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/keuzelijsten.js' });
  return page.evaluate(() => {
    const b = window.keuzelijstenBeheer();
    return [
      b.keuzeLabel({ name: 'Extra kaas', price_adjustment: '0.50' }),
      b.keuzeLabel({ name: 'Taart groot', getal: 12, price_adjustment: '1128.55' }),
      b.keuzeLabel({ name: 'Zonder korst', price_adjustment: '-1128.55' }),
      b.keuzeLabel({ name: 'Gewoon', price_adjustment: '0.00' }),
      b.keuzeLabel({ name: 'Leeg', getal: '', price_adjustment: null }),
    ];
  });
}

test('NL: meerprijs met plusteken en euroteken, minprijs met minteken, niets bij nul', async ({ page }) => {
  expect(await labels(page, 'nl')).toEqual([
    'Extra kaas +€ 0,50', 'Taart groot (12) +€ 1.128,55', 'Zonder korst -€ 1.128,55', 'Gewoon', 'Leeg',
  ]);
});

test('EN, DE en FR: de meerprijs volgt de paginataal', async ({ page }) => {
  expect((await labels(page, 'en')).slice(0, 3)).toEqual(['Extra kaas +€0.50', 'Taart groot (12) +€1,128.55', 'Zonder korst -€1,128.55']);
  expect((await labels(page, 'de')).slice(0, 2)).toEqual(['Extra kaas +0,50\u00a0€', 'Taart groot (12) +1.128,55\u00a0€']);
  expect((await labels(page, 'fr')).slice(0, 2)).toEqual(['Extra kaas +0,50\u00a0€', 'Taart groot (12) +1\u00a0128,55\u00a0€']);
});

test('naam en meerprijs zijn ook los op te vragen, voor twee kolommen in de lijst', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/keuzelijsten.js' });
  expect(await page.evaluate(() => {
    const b = window.keuzelijstenBeheer();
    const keuzes = [
      { name: 'Bladgoud', price_adjustment: '1128.55' },
      { name: 'Extra laag', getal: 2, price_adjustment: '0.50' },
      { name: 'Zonder topper', price_adjustment: '-5.00' },
      { name: 'Gewoon', price_adjustment: '0.00' },
    ];
    return keuzes.map((k) => [b.keuzeNaam(k), b.keuzePrijs(k)]);
  })).toEqual([['Bladgoud', '+€ 1.128,55'], ['Extra laag (2)', '+€ 0,50'], ['Zonder topper', '-€ 5,00'], ['Gewoon', '']]);
});
