// Browser-unit-test voor "Eerder besteld" (static/js/webshop/eerder-besteld.js,
// docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const PRODUCTEN = [
  { id: 1, name: 'Brood', price: '3.45' },
  { id: 2, name: 'Koffie', price: '10.50', badge_type: 'soldout' },
  { id: 3, name: 'Meel', price: '2.00', availability: { sold_out: true } },
];

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/eerder-besteld.js' });
});

test('regels: volgorde van de server, alleen wat de winkel nog toont', async ({ page }) => {
  const uit = await page.evaluate((p) => window.EerderBesteld.regels(
    [{ id: 3, keer: 1 }, { id: 9, keer: 4 }, { id: 1, keer: 2 }, { id: 2, keer: 1 }], p
  ).map((r) => [r.product.name, r.keer, r.op]), PRODUCTEN);
  expect(uit).toEqual([['Meel', 1, true], ['Brood', 2, false], ['Koffie', 1, true]]);
});

test('subregel: prijs en keer, of de tekst van de bakker', async ({ page }) => {
  const uit = await page.evaluate((p) => {
    const s = window.EerderBesteld.subregel;
    return [
      s({ product: p[0], keer: 2, op: false }),
      s({ product: p[0], keer: 1, op: false }),
      s({ product: p[1], keer: 1, op: true }, 'Even op'),
      s({ product: p[1], keer: 1, op: true }, ''),
    ].map((t) => t.replace(/ /g, ' '));
  }, PRODUCTEN);
  expect(uit).toEqual(['€ 3,45 · 2 keer besteld', '€ 3,45 · 1 keer besteld', 'Even op', 'Uitverkocht']);
});

test('plusje stuurt het product naar de winkel en toont even een vinkje', async ({ page }) => {
  const uit = await page.evaluate(async () => {
    const ontvangen = [];
    window.addEventListener('winkel-voeg-toe', (e) => ontvangen.push(e.detail));
    const c = window.eerderBesteld('Even op');
    c.plus({ product: { id: 1 }, op: false });
    c.plus({ product: { id: 2 }, op: true });
    return [ontvangen, c.toegevoegd];
  });
  expect(uit).toEqual([[1], 1]);
});
