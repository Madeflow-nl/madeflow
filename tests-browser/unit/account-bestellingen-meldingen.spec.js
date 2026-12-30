// Browser-unit-test voor batch 51T005: de meldingen van de component `bestellingen` volgen de
// statische taalcatalogus; zonder catalogus blijven ze woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/account-bestellingen-meldingen.spec.js

const { test, expect } = require('@playwright/test');

async function meldingen(page, catalogus, naam) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
    window.__fabriek = {};
    window.Alpine = { data: (n, fabriek) => { window.__fabriek[n] = fabriek; } };
    localStorage.removeItem('cart');
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/account-bestellingen.js' });
  return page.evaluate(async (productnaam) => {
    document.dispatchEvent(new Event('alpine:init'));
    window.fetch = () => Promise.resolve({ ok: true });
    const b = window.__fabriek.bestellingen();
    const uit = [];
    await b.acceptReminder(1);
    uit.push(b.toastMsg);
    await b.disableReminder();
    uit.push(b.toastMsg);
    b.addNewProduct(7, productnaam, '4.50', '');
    uit.push(b.toastMsg);
    return uit;
  }, naam);
}

test('NL: meldingen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await meldingen(page, null, 'Desem')).toEqual([
    'Herinnering ingesteld!', 'Herinnering uitgeschakeld', 'Desem toegevoegd aan winkelwagen',
  ]);
});

test('met catalogus: meldingen vertaald als hele zin', async ({ page }) => {
  const fr = {
    'Herinnering ingesteld!': 'Rappel activé !',
    'Herinnering uitgeschakeld': 'Rappel désactivé',
    '%(naam)s toegevoegd aan winkelwagen': 'Dans votre panier : %(naam)s',
  };
  expect(await meldingen(page, fr, 'Pain aux céréales')).toEqual([
    'Rappel activé !', 'Rappel désactivé', 'Dans votre panier : Pain aux céréales',
  ]);
});

test('productnaam met vervangpatroon blijft letterlijk', async ({ page }) => {
  const en = { '%(naam)s toegevoegd aan winkelwagen': '%(naam)s added to your basket' };
  const uit = await meldingen(page, en, 'Brood $& co');
  expect(uit[2]).toBe('Brood $& co added to your basket');
});
