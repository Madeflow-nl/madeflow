// Getoonde optieversie: bewaren, meesturen en herstellen na 409 (COMMIT_49C002).
const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CATALOGUS = [
  { id: 10, options: [{ id: 7, name: 'Tranché', price_adjustment: '0.25', text_language: 'fr', text_version: 3 }],
    variants: [{ id: 11, options: [{ id: 8, name: 'Entier', price_adjustment: '0', text_language: 'nl', text_version: null }] }] },
];

async function laad(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-content-version.js' });
}

test('catalogusoptie wordt taal en versie, NL zonder versie', async ({ page }) => {
  await laad(page);
  const shown = await page.evaluate((cat) => CheckoutContentVersion.shownOptions(cat[0].options.concat(cat[0].variants[0].options)), CATALOGUS);
  expect(shown).toEqual([
    { option_id: 7, language: 'fr', version: 3 },
    { option_id: 8, language: 'nl', version: null },
  ]);
});

test('payload stuurt bewaarde versie mee en laat oude regels ongewijzigd', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
    document.body.innerHTML = '<input name="turnstile_token" value="x">';
  });
  await page.addScriptTag({ url: '/static/js/webshop/checkout-content-version.js' });
  await loadCheckoutScripts(page);
  const lines = await page.evaluate(() => {
    const state = { items: [
      { product_id: 1, quantity: 1, selected_option_ids: [7], shown_options: [{ option_id: 7, language: 'fr', version: 3 }] },
      { product_id: 2, quantity: 2, selected_option_ids: [] },
    ], fulfilmentType: 'digital', $store: {} };
    return CheckoutSubmitPayload.build(state, document).lines;
  });
  expect(lines[0].shown_options).toEqual([{ option_id: 7, language: 'fr', version: 3 }]);
  expect('shown_options' in lines[1]).toBe(false);
});

test('409 werkt de genoemde regel bij, bewaart aantal en vraagt opnieuw bevestigen', async ({ page }) => {
  await laad(page);
  await page.route('**/api/products/', (route) => route.fulfill({ json: CATALOGUS }));
  const result = await page.evaluate(async () => {
    localStorage.setItem('cart', '[]');
    const state = { error: null, items: [
      { product_id: 10, quantity: 3, selected_option_ids: [7], options_display: [{ name: 'Gesneden', price: '0.25' }] },
      { product_id: 12, quantity: 1, selected_option_ids: [] },
    ] };
    const melding = CheckoutContentVersion.herstel(state, [0]);
    await new Promise((r) => setTimeout(r, 200));
    return { melding, state, opgeslagen: JSON.parse(localStorage.getItem('cart')) };
  });
  expect(result.melding).toContain('bevestig je bestelling opnieuw');
  expect(result.state.items[0].quantity).toBe(3);
  expect(result.state.items[0].options_display).toEqual([{ name: 'Tranché', price: '0.25' }]);
  expect(result.state.items[0].shown_options).toEqual([{ option_id: 7, language: 'fr', version: 3 }]);
  expect(result.state.items[1]).toEqual({ product_id: 12, quantity: 1, selected_option_ids: [] });
  expect(result.opgeslagen[0].shown_options[0].version).toBe(3);
  expect(result.state.error).toBe(null);
});

test('verdwenen optie of mislukte catalogus vraagt de pagina te vernieuwen', async ({ page }) => {
  await laad(page);
  await page.route('**/api/products/', (route) => route.fulfill({ status: 500, body: '' }));
  const fout = await page.evaluate(async () => {
    const state = { error: null, items: [{ product_id: 10, quantity: 1, selected_option_ids: [99] }] };
    CheckoutContentVersion.herstel(state, [0]);
    await new Promise((r) => setTimeout(r, 200));
    return state.error;
  });
  expect(fout).toContain('Vernieuw de pagina');
});
