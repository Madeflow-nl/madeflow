// Browser-unit-test voor de melding van de bestelcontroller van de kassa in de paginataal
// (BO02T054): static/js/kassa/bestelling.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// een andere taal krijgt de zin uit de catalogus. De foutreden van de server (bestaande klant,
// veldfouten) blijft zoals hij komt.

const { test, expect } = require('@playwright/test');

const EN = { 'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.' };

async function uitkomst(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.addScriptTag({ url: '/static/js/kassa/bestelling.js' });
  return page.evaluate(async () => {
    const wacht = (ms) => new Promise((klaar) => setTimeout(klaar, ms));
    const b = window.kassaBestelling();
    b.customerType = 'anonymous';
    b.fulfilmentType = 'pickup';
    b.pickupDate = '2026-11-20';
    b.pickupLocation = '1';
    b.slotOptions = [];
    b.orderLines = [{ productId: 1, qty: 1, unitPrice: 2, productName: 'Brood' }];
    window.fetch = () => Promise.reject(new Error('offline'));
    b.placeOrder();
    await wacht(20);
    const netwerk = b.placeError;
    b.placing = false;
    window.fetch = () => Promise.resolve({
      ok: false,
      json: () => Promise.resolve({ detail: 'Deze klant bestaat al.' }),
    });
    b.placeOrder();
    await wacht(20);
    return { netwerk, server: b.placeError };
  });
}

test('BO02T054 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await uitkomst(page, null)).toEqual({
    netwerk: 'Netwerkfout. Probeer opnieuw.',
    server: 'Deze klant bestaat al.',
  });
});

test('BO02T054 EN uit de catalogus: de reden van de server blijft', async ({ page }) => {
  expect(await uitkomst(page, EN)).toEqual({
    netwerk: 'Network error. Please try again.',
    server: 'Deze klant bestaat al.',
  });
});
