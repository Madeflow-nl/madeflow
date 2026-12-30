// Browser-unit-test voor de teksten van het kassa-mandje in de paginataal (BO02T038):
// static/js/kassa/cart.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal
// krijgt hele zinnen uit de catalogus, de productnaam komt er ongewijzigd in.

const { test, expect } = require('@playwright/test');

const DE = {
  '%(aantal)sx %(product)s toegevoegd': '%(aantal)sx %(product)s hinzugefügt',
  '%(product)s toegevoegd': '%(product)s hinzugefügt',
  'Losse verkoop': 'Freier Verkauf',
  'Er ging iets mis. Controleer en probeer opnieuw.': 'Etwas ist schiefgelaufen. Prüfe es und versuche es erneut.',
};

async function meldingen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    window.getoond = [];
    window.showToast = (soort, tekst) => window.getoond.push(tekst);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  return page.evaluate(() => {
    const c = window.kassaCartMixin();
    c.cartStorageKey = 'kassa_talen_test';
    c.addToCart({ productId: 5, qty: 2, product: { name: 'Volkoren %(aantal)s' }, unitPrice: 3 });
    c.addToCart({ isFree: true, freeAmount: 4, qty: 1, rate: 0.09 });
    c.addToCart({ isFree: true, freeAmount: 4, qty: 1, rate: 0.09, productName: 'Diversen' });
    localStorage.removeItem('kassa_talen_test');
    return {
      toasts: window.getoond,
      vrij: c.orderLines.filter((l) => l.isFree).map((l) => l.productName),
      fout: [c._errText({}), c._errText({ detail: 'Van de server' })],
    };
  });
}

test('BO02T038 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  const u = await meldingen(page, null);
  expect(u.toasts).toEqual(['2x Volkoren %(aantal)s toegevoegd', 'Losse verkoop toegevoegd', 'Diversen toegevoegd']);
  expect(u.vrij).toEqual(['Losse verkoop', 'Diversen']);
  expect(u.fout).toEqual(['Er ging iets mis. Controleer en probeer opnieuw.', 'Van de server']);
});

test('BO02T038 DE uit de catalogus: zinnen vertaald, productnamen en servertekst niet', async ({ page }) => {
  const u = await meldingen(page, DE);
  expect(u.toasts).toEqual(['2x Volkoren %(aantal)s hinzugefügt', 'Freier Verkauf hinzugefügt', 'Diversen hinzugefügt']);
  expect(u.vrij).toEqual(['Freier Verkauf', 'Diversen']);
  expect(u.fout).toEqual(['Etwas ist schiefgelaufen. Prüfe es und versuche es erneut.', 'Van de server']);
});
