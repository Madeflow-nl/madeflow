const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

test('bedragen houden Nederlandse EUR-weergave en veranderen het mandje niet', async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => {
    window.Alpine = { data(name, factory) { if (name === 'checkout') window.makeCheckout = factory; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/calendar-utils.js' });
  await loadCheckoutScripts(page);
  const result = await page.evaluate(() => {
    document.dispatchEvent(new Event('alpine:init'));
    const checkout = window.makeCheckout('pickup', {}, false);
    checkout.items = [{ product_id: 7, price: '4.50', quantity: 2 }];
    const before = JSON.stringify(checkout.items);
    return {
      labels: [0, 9, 1234.56, -4.5].map(value => checkout.formatPrice(value)),
      total: checkout.totalAmount,
      unchanged: before === JSON.stringify(checkout.items),
    };
  });
  expect(result).toEqual({
    labels: ['€\u00a00,00', '€\u00a09,00', '€\u00a01.234,56', '€\u00a0-4,50'],
    total: 9,
    unchanged: true,
  });
});
