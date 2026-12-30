// Batch 49T019: meldingen van de actiecode in de paginataal; zonder catalogus NL.
const { test, expect } = require('@playwright/test');

async function melding(page, catalogus, fetchFaalt) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-promo-state.js' });
  return page.evaluate(async (faalt) => {
    const store = CheckoutPromo.createStore({ fetch: () => Promise.reject(new Error('x')) });
    if (faalt) {
      store.context = { lines: [{ product_id: 1, quantity: 1 }] };
      store.input = 'CODE5';
    }
    await store.apply();
    return store.error;
  }, fetchFaalt);
}

test('actiecodemeldingen: NL ongewijzigd, met catalogus vertaald', async ({ page }) => {
  expect(await melding(page, null, false)).toBe('Vul je actiecode in.');
  expect(await melding(page, null, true)).toBe('We konden je actiecode nu niet controleren. Probeer het zo nog eens.');
  const de = {
    'Vul je actiecode in.': 'Gib deinen Aktionscode ein.',
    'We konden je actiecode nu niet controleren. Probeer het zo nog eens.': 'Wir konnten deinen Aktionscode gerade nicht prüfen. Versuch es gleich noch einmal.',
  };
  expect(await melding(page, de, false)).toBe('Gib deinen Aktionscode ein.');
  expect(await melding(page, de, true)).toBe('Wir konnten deinen Aktionscode gerade nicht prüfen. Versuch es gleich noch einmal.');
});
