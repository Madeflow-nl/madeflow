// Browser-unit-test voor batch 49T014: cadeauknop, toeslagzin, boekingsdagen en de knop bij
// een vertaald serverlabel in de paginataal. Zonder catalogus woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-betaallabels-talen.spec.js

const { test, expect } = require('@playwright/test');

const FR = {
  'Bestel mijn cadeaubroodje': 'Commander mon petit pain cadeau',
  'Kies een %(dagen)s.': 'Choisissez un %(dagen)s.',
  'Een %(dag)s met "vol" is al geboekt.': 'Un %(dag)s marqué « complet » est déjà réservé.',
  'Een dag met "vol" is al geboekt.': 'Un jour marqué « complet » est déjà réservé.',
};
const FR_MEERVOUD = ['Encore %(aantal)s article et le supplément ne s’applique plus.',
  'Encore %(aantal)s articles et le supplément ne s’applique plus.'];

async function teksten(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(({ taal, catalogus, meervoud }) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (c === 'dagen' && s === 'of' ? 'ou' : s),
        ngettext: (s, p, n) => (n > 1 ? meervoud[1] : meervoud[0]),
      };
    }
  }, { taal, catalogus, meervoud: FR_MEERVOUD });
  for (const src of ['cart-availability.js', 'checkout-boeking.js', 'checkout-toeslag.js',
    'checkout-payment-label.js', 'checkout-gift-state.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  return page.evaluate(() => {
    const boeking = (dagen, vol) => Object.assign(window.CheckoutBoeking.extend({}), {
      isBoeking: true, boekingDagen: dagen, closedDates: vol ? [{ date: '2026-10-04', vol: true }] : [],
    }).boekingDagenHint;
    const toeslag = (stuks) => Object.assign(window.CheckoutToeslag.extend({
      get totalAmount() { return 0; }, get vatAmount() { return 0; },
    }), { items: [{ quantity: stuks }], fulfilmentType: 'delivery', toeslagGrens: 15, toeslagBedrag: 5 }).toeslagHint;
    const fr = [{ value: 'mollie', label: 'Payer en ligne' }];
    return {
      boeking: [boeking([7], false), boeking([7], true), boeking([6, 7], true)],
      toeslag: [toeslag(14), toeslag(12)],
      knop: window.CheckoutPaymentLabel.cta('mollie', fr),
      cadeau: window.CheckoutGift.FREE_CTA,
    };
  });
}

test('NL zonder catalogus: woordelijk de bestaande zinnen', async ({ page }) => {
  const uit = await teksten(page, 'nl', null);
  expect(uit.boeking).toEqual(['Kies een zondag.', 'Kies een zondag. Een zondag met "vol" is al geboekt.',
    'Kies een zaterdag of zondag. Een dag met "vol" is al geboekt.']);
  expect(uit.toeslag).toEqual(['Nog 1 stuk, dan vervalt de toeslag.', 'Nog 3 stuks, dan vervalt de toeslag.']);
});

test('FR met catalogus: hele zinnen, dagen en voegwoord in de paginataal', async ({ page }) => {
  const uit = await teksten(page, 'fr', FR);
  expect(uit.boeking).toEqual(['Choisissez un dimanche.',
    'Choisissez un dimanche. Un dimanche marqué « complet » est déjà réservé.',
    'Choisissez un samedi ou dimanche. Un jour marqué « complet » est déjà réservé.']);
  expect(uit.toeslag).toEqual(['Encore 1 article et le supplément ne s’applique plus.',
    'Encore 3 articles et le supplément ne s’applique plus.']);
  // Vertaald serverlabel van Online betalen: geen "Payer avec Payer en ligne".
  expect(uit.knop).toBe('Payer en ligne');
});
