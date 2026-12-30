// Browser-unit-test voor de meldingen van het upsell-sheet in de paginataal (BO02T040):
// static/js/kassa/upsell.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal
// krijgt de zinnen uit de catalogus, een reden van de verkoop-kant wordt ongewijzigd getoond.

const { test, expect } = require('@playwright/test');

const EN = {
  'Verkoop kon de artikelen niet overnemen.': 'The sales screen could not take over the items.',
  'Voeg eerst een artikel toe.': 'Add an item first.',
  'Netwerkfout. Probeer opnieuw.': 'Network error. Please try again.',
};

async function meldingen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/kassa/cart.js' });
  await page.addScriptTag({ url: '/static/js/kassa/upsell.js' });
  return page.evaluate(async () => {
    const u = window.kassaUpsellSheet({ orderId: 1 });
    u.confirm();
    const leeg = u.sheetError;
    u.orderLines = [{ productId: 1, qty: 1, unitPrice: 1 }];
    u.naarLosseBon();
    const geweigerd = u.sheetError;
    const luister = (ev) => { ev.detail.reden = 'Er staat een tafel open.'; };
    window.addEventListener('kassa:losse-bon', luister);
    u.naarLosseBon();
    const reden = u.sheetError;
    window.removeEventListener('kassa:losse-bon', luister);
    window.fetch = () => Promise.reject(new Error('offline'));
    u.confirm();
    await new Promise((klaar) => setTimeout(klaar, 20));
    return { leeg, geweigerd, reden, netwerk: u.sheetError };
  });
}

test('BO02T040 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await meldingen(page, null)).toEqual({
    leeg: 'Voeg eerst een artikel toe.',
    geweigerd: 'Verkoop kon de artikelen niet overnemen.',
    reden: 'Er staat een tafel open.',
    netwerk: 'Netwerkfout. Probeer opnieuw.',
  });
});

test('BO02T040 EN uit de catalogus', async ({ page }) => {
  expect(await meldingen(page, EN)).toEqual({
    leeg: 'Add an item first.',
    geweigerd: 'The sales screen could not take over the items.',
    reden: 'Er staat een tafel open.',
    netwerk: 'Network error. Please try again.',
  });
});
