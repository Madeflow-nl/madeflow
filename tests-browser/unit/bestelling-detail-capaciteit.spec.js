// Browser-unit-test voor static/js/order-detail.js (BO04T134): een cap-weigering wordt aan
// `capacity_problems` herkend, niet aan de Nederlandse zin. In elke taal opent de modal met
// productnaam, beschikbaar en gevraagd uit de gestructureerde velden.

const { test, expect } = require('@playwright/test');

async function boot(page, antwoord) {
  await page.goto('/');
  await page.evaluate((antwoord) => {
    window.showToast = () => {};
    window.showConfirm = () => {};
    window.Alpine = { data(naam, fabriek) { window.__od = fabriek(); window.__od.$root = { querySelector: () => window.__magOverrulen ? {} : null }; window.__magOverrulen = true; } };
    window.gettext = window.gettext || ((t) => t);
    window.fetch = () => Promise.resolve({ status: 400, json: () => Promise.resolve(antwoord) });
  }, antwoord);
  await page.addScriptTag({ url: '/static/js/order-detail-capaciteit.js' });
  await page.addScriptTag({ url: '/static/js/order-detail.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function modal(page) {
  return page.evaluate(async () => {
    const o = window.__od;
    o.orderId = 7;
    o.orderLines = [{ id: 1, quantity: 9, unitPriceIncl: '3.50' }];
    o._doSaveLines(false, false);
    await new Promise((klaar) => setTimeout(klaar, 50));
    const m = o.capacityModal;
    return { open: m.open, naam: m.productName, beschikbaar: m.available, gevraagd: m.requested, over: m.overage };
  });
}

test('BO04T134 Engelse weigerzin: modal opent op de vlag, cijfers uit capacity_problems', async ({ page }) => {
  await boot(page, {
    success: false,
    capacity: true,
    error: 'Change not possible: Brood - 5 still available (requested: 9).',
    capacity_problems: [{ product_id: 3, product_name: 'Brood', requested: 9, available: 5 }],
  });
  expect(await modal(page)).toEqual({ open: true, naam: 'Brood', beschikbaar: 5, gevraagd: 9, over: 4 });
});

test('BO04T134 Nederlandse zin zonder capacity_problems: terugval op de tekst', async ({ page }) => {
  await boot(page, { success: false, capacity: true, error: 'Wijziging niet mogelijk: Brood - nog 5 beschikbaar (gevraagd: 9).' });
  expect(await modal(page)).toEqual({ open: true, naam: 'Brood', beschikbaar: 5, gevraagd: 9, over: 4 });
});

test('BO04T134 andere fout opent de modal niet', async ({ page }) => {
  await boot(page, { success: false, error: 'Something else went wrong' });
  expect((await modal(page)).open).toBe(false);
});

test('tekort in een deegpot: modal opent met de zin van de server, zonder aantallen', async ({ page }) => {
  await boot(page, {
    success: false,
    capacity: true,
    error: 'Change not possible: Wit deeg - not enough dough for this combination (4 kg left, requested: 6 kg).',
    capacity_problems: [{ product_id: 3, product_name: 'Brood', requested: 9, available: 0, pool_name: 'Wit deeg' }],
  });
  expect(await modal(page)).toEqual({ open: true, naam: 'dit product', beschikbaar: null, gevraagd: null, over: null });
  expect(await page.evaluate(() => window.__od.capacityModal.isPot)).toBe(true);
});

test('zonder overrule-modal in de pagina blijft het een gewone foutmelding', async ({ page }) => {
  await boot(page, {
    success: false,
    capacity: true,
    error: 'Change not possible: Brood - 5 still available (requested: 9).',
    capacity_problems: [{ product_id: 3, product_name: 'Brood', requested: 9, available: 5 }],
  });
  await page.evaluate(() => { window.__magOverrulen = false; });
  expect((await modal(page)).open).toBe(false);
});
