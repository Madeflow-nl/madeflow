// Browser-unit-test voor de weigermeldingen van de losse bon in de paginataal (BO02T039):
// static/js/kassa/verkoop_losse_bon.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt de zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const FR = {
  'Er staat een tafel open. Sluit die eerst.': 'Une table est ouverte. Fermez-la d’abord.',
  'Er staat nog een verkoop open. Reken die eerst af of maak hem leeg.':
    'Une vente est encore ouverte. Encaissez-la d’abord ou videz-la.',
};

async function redenen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/verkoop_losse_bon.js' });
  return page.evaluate(() => {
    const m = window.kassaLosseBonMixin();
    const lines = [{ productId: 1, qty: 1 }];
    const tafel = { lines, reden: '' };
    m._ontvangLosseBon.call({ zaalActief: { id: 1 }, orderLines: [], checkoutStep: 'cart' }, tafel);
    const open = { lines, reden: '' };
    m._ontvangLosseBon.call({ zaalActief: null, orderLines: [{}], checkoutStep: 'cart' }, open);
    return [tafel.reden, open.reden];
  });
}

test('BO02T039 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await redenen(page, null)).toEqual([
    'Er staat een tafel open. Sluit die eerst.',
    'Er staat nog een verkoop open. Reken die eerst af of maak hem leeg.',
  ]);
});

test('BO02T039 FR uit de catalogus', async ({ page }) => {
  expect(await redenen(page, FR)).toEqual([
    'Une table est ouverte. Fermez-la d’abord.',
    'Une vente est encore ouverte. Encaissez-la d’abord ou videz-la.',
  ]);
});
