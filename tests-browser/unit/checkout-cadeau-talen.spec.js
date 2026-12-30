// Browser-unit-test voor batch 49T016: de vervaldatum van de cadeaucode staat in de
// paginataal, want de zin eromheen is vertaald. NL blijft woordelijk "24 december 2026".
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-cadeau-talen.spec.js

const { test, expect } = require('@playwright/test');

async function vervaldatum(page, taal) {
  await page.goto('/');
  await page.evaluate((t) => document.documentElement.setAttribute('lang', t), taal);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-gift-state.js' });
  return page.evaluate(() => {
    const store = CheckoutGift.createStore({ storage: null });
    store.quote = { valid_until: '2026-12-24' };
    return store.validUntilLabel;
  });
}

test('NL: vervaldatum ongewijzigd', async ({ page }) => {
  expect(await vervaldatum(page, 'nl')).toBe('24 december 2026');
});

test('EN, DE en FR: vervaldatum in de paginataal', async ({ page }) => {
  expect(await vervaldatum(page, 'en')).toBe('24 December 2026');
  expect(await vervaldatum(page, 'de')).toBe('24. Dezember 2026');
  expect(await vervaldatum(page, 'fr')).toBe('24 décembre 2026');
});

// Batch 49T017: meldingen van de cadeaucode in de paginataal; zonder catalogus NL.
async function melding(page, catalogus, fetchFaalt) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-gift-state.js' });
  return page.evaluate(async (faalt) => {
    const deps = { storage: null, fetch: () => Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) }) };
    const store = CheckoutGift.createStore(deps);
    if (!faalt) { await store.apply({}); return store.error; }
    store.input = 'ABC';
    await store.apply({ lines: [], fulfilment_type: 'pickup' });
    return store.error;
  }, fetchFaalt);
}

test('cadeaumeldingen: NL ongewijzigd, met catalogus vertaald', async ({ page }) => {
  expect(await melding(page, null, false)).toBe('Vul de cadeaucode uit je mail in.');
  expect(await melding(page, null, true)).toBe('We konden je cadeaucode nu niet controleren. Probeer het zo nog eens.');
  const en = {
    'Vul de cadeaucode uit je mail in.': 'Enter the gift code from your email.',
    'We konden je cadeaucode nu niet controleren. Probeer het zo nog eens.': 'We couldn’t check your gift code just now. Please try again shortly.',
  };
  expect(await melding(page, en, false)).toBe('Enter the gift code from your email.');
  expect(await melding(page, en, true)).toBe('We couldn’t check your gift code just now. Please try again shortly.');
});
