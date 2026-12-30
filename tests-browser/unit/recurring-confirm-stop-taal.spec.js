// Browser-unit-test voor batch 61T015: de Daarna-zin van de stop-bevestiging uit
// static/js/webshop/recurring_confirm.js volgt de paginataal; zonder catalogus woordelijk NL.
// `laatste_tekst` komt al in de taal van de klant van de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-confirm-stop-taal.spec.js

const { test, expect } = require('@playwright/test');

async function daarna(page, catalogus, dag) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/recurring_confirm.js' });
  return page.evaluate((d) => {
    const m = window.recurringConfirmMixin();
    const uit = [];
    for (const [intrekken, laatste] of [[true, d], [false, d], [false, '']]) {
      m.stopModal = { intrekken: intrekken, data: { laatste_tekst: laatste } };
      uit.push(m.stopDaarna());
    }
    m.stopModal = { intrekken: false, data: null };
    uit.push(m.stopDaarna());
    return uit;
  }, dag);
}

test('NL: Daarna-zin ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await daarna(page, null, 'donderdag 07 mei')).toEqual([
    'Je vaste bestelling start dan niet.',
    'Na donderdag 07 mei komen er geen bestellingen meer.',
    'Daarna komen er geen bestellingen meer. Je kunt altijd een nieuwe vaste bestelling beginnen.',
    '',
  ]);
});

test('met catalogus: hele zinnen in de paginataal, "$&" letterlijk', async ({ page }) => {
  const de = {
    'Je vaste bestelling start dan niet.': 'Deine wiederkehrende Bestellung startet dann nicht.',
    'Na %(dag)s komen er geen bestellingen meer.': 'Nach %(dag)s kommen keine Bestellungen mehr.',
    'Daarna komen er geen bestellingen meer. Je kunt altijd een nieuwe vaste bestelling beginnen.':
      'Danach kommen keine Bestellungen mehr. Du kannst jederzeit eine neue wiederkehrende Bestellung beginnen.',
  };
  expect(await daarna(page, de, 'Donnerstag, 7. Mai $&')).toEqual([
    'Deine wiederkehrende Bestellung startet dann nicht.',
    'Nach Donnerstag, 7. Mai $& kommen keine Bestellungen mehr.',
    'Danach kommen keine Bestellungen mehr. Du kannst jederzeit eine neue wiederkehrende Bestellung beginnen.',
    '',
  ]);
});
