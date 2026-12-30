// Browser-unit-test voor batch 49T012: tekst onder de tegel Bezorgen en de verzendsoortzin
// in de paginataal (static/js/webshop/checkout-verzenden.js). Zonder catalogus woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-tegels-talen.spec.js

const { test, expect } = require('@playwright/test');

const EN = {
  'Gratis verzending!': 'Free shipping!',
  'Nog %(bedrag)s tot gratis verzending': '%(bedrag)s more for free shipping',
  'Per post, gratis': 'By post, free',
  'Per post, %(bedrag)s': 'By post, %(bedrag)s',
  'Per post, vanaf %(bedrag)s': 'By post, from %(bedrag)s',
  'Per post': 'By post',
  '%(bedrag)s bezorgkosten': '%(bedrag)s delivery charge',
  'Gratis - wij bezorgen bij jou': 'Free - we deliver to you',
  'Per post als pakket: %(bedrag)s': 'Parcel post: %(bedrag)s',
};

async function teksten(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-verzenden.js' });
  return page.evaluate(() => {
    const basis = { verzendConfigGeladen: true, allowsOnAccount: false, freeShippingThreshold: null,
      freeShipping: false, subtotal: 10, dagKiezen: true, verzendQuote: null, postVanaf: null,
      shippingFeePrice: 0, fulfilmentType: 'delivery', formatPrice: (n) => 'EUR ' + n.toFixed(2) };
    const maak = (extra) => Object.assign(window.CheckoutVerzenden.extend({}), basis, extra);
    const pakket = { soort: 'pakket', prijs: '6.95', gratis: false };
    return [
      maak({ freeShippingThreshold: 50, freeShipping: true }).bezorgTegelTekst,
      maak({ freeShippingThreshold: 50 }).bezorgTegelTekst,
      maak({ dagKiezen: false, verzendQuote: { gratis: true } }).bezorgTegelTekst,
      maak({ dagKiezen: false, verzendQuote: pakket }).bezorgTegelTekst,
      maak({ dagKiezen: false, postVanaf: 4.25 }).bezorgTegelTekst,
      maak({ dagKiezen: false, postVanaf: 0 }).bezorgTegelTekst,
      maak({ shippingFeePrice: 2.5 }).bezorgTegelTekst,
      maak({}).bezorgTegelTekst,
      maak({ dagKiezen: false, verzendQuote: pakket }).verzendSoortZin,
    ];
  });
}

test('NL zonder catalogus: woordelijk de bestaande tegelteksten', async ({ page }) => {
  expect(await teksten(page, null)).toEqual([
    '<span class="tile-hint tile-hint-success">✓ Gratis verzending!</span>',
    '<span class="tile-hint tile-hint-progress">Nog EUR 40.00 tot gratis verzending</span>',
    'Per post, gratis',
    'Per post, EUR 6.95',
    'Per post, vanaf EUR 4.25',
    'Per post',
    'EUR 2.50 bezorgkosten',
    'Gratis - wij bezorgen bij jou',
    'Per post als pakket: EUR 6.95',
  ]);
});

test('EN met catalogus: hele zinnen, bedrag op zijn plek', async ({ page }) => {
  expect(await teksten(page, EN)).toEqual([
    '<span class="tile-hint tile-hint-success">✓ Free shipping!</span>',
    '<span class="tile-hint tile-hint-progress">EUR 40.00 more for free shipping</span>',
    'By post, free',
    'By post, EUR 6.95',
    'By post, from EUR 4.25',
    'By post',
    'EUR 2.50 delivery charge',
    'Free - we deliver to you',
    'Parcel post: EUR 6.95',
  ]);
});

test('een vertaling met < breekt de tegel-HTML niet', async ({ page }) => {
  const uit = await teksten(page, { 'Per post': '<b>x</b>' });
  expect(uit[5]).toBe('&lt;b&gt;x&lt;/b&gt;');
});
