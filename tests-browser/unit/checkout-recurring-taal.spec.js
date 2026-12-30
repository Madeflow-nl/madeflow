// Browser-unit-test voor batch 61T004: ritmezin, datum en productopsomming van de vaste
// bestelling in de checkout volgen de paginataal; zonder catalogus blijft alles woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-recurring-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([t, c]) => {
    document.documentElement.setAttribute('lang', t);
    if (c) {
      window.django = {
        gettext: (s) => c[s] || s,
        pgettext: (ctx, s) => c[ctx + '\u0004' + s] || s,
      };
    }
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-recurring.js' });
  return page.evaluate(() => {
    const state = window.CheckoutRecurring.createState({ canStart: true, customerId: 42 });
    state.startDate = '2026-11-20';
    const uit = [state.ritmeZin];
    state.frequency = 'specific_weekdays';
    uit.push(state.ritmeZin);
    state.frequency = 'custom_interval';
    state.intervalDays = 10;
    state.startDate = '';
    uit.push(state.ritmeZin);
    uit.push(window.CheckoutRecurring.itemsText([
      { quantity: 2, name: 'Pain aux céréales' },
      { quantity: 1, name: 'Desem $&' },
      { quantity: 3, name: 'Krentenbol' },
    ]));
    return uit;
  });
}

test('NL: zinnen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, 'nl', null)).toEqual([
    'Elke week, voor het eerst op vrijdag 20 november 2026.',
    'Op de gekozen weekdagen, voor het eerst op vrijdag 20 november 2026.',
    'Om de 10 dagen.',
    '2x Pain aux céréales, 1x Desem $& en 3x Krentenbol.',
  ]);
});

test('met catalogus: hele zinnen, datum en opsomming in de paginataal', async ({ page }) => {
  const fr = {
    'Elke week': 'Chaque semaine',
    'Op de gekozen weekdagen': 'Les jours de la semaine choisis',
    '%(ritme)s, voor het eerst op %(datum)s.': '%(ritme)s, pour la première fois le %(datum)s.',
    'Om de %(aantal)s dagen': 'Tous les %(aantal)s jours',
    'opsomming\u0004%(reeks)s en %(laatste)s': '%(reeks)s et %(laatste)s',
  };
  expect(await zinnen(page, 'fr', fr)).toEqual([
    'Chaque semaine, pour la première fois le vendredi 20 novembre 2026.',
    'Les jours de la semaine choisis, pour la première fois le vendredi 20 novembre 2026.',
    'Tous les 10 jours.',
    '2x Pain aux céréales, 1x Desem $& et 3x Krentenbol.',
  ]);
});
