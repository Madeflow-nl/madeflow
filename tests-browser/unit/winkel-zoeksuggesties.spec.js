// Browser-unit-test voor de zoekbalk in de kop van het website-thema
// (static/js/webshop/winkel-zoeksuggesties.js, docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const CATEGORIEEN = [
  { id: 1, name: 'Meel & bakken', slug: 'meel' },
  { id: 2, name: 'Gereedschap', slug: 'gereedschap' },
];
const PRODUCTEN = [
  { id: 10, name: 'Roggemeel', price: '3.50', categories: [CATEGORIEEN[0]] },
  { id: 11, name: 'Roggedesem met roggemeel', price: '5.00', categories: [CATEGORIEEN[0]] },
  { id: 12, name: 'Rijsmandje van riet', price: null, categories: [CATEGORIEEN[1]] },
];

async function laad(page) {
  await page.goto('/');
  for (const f of ['winkel-zoeker', 'winkel-zoeksuggesties']) {
    await page.addScriptTag({ url: `/static/js/webshop/${f}.js` });
  }
}

test('leeg veld toont de categorieën als snelknoppen', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(([p, c]) => window.WinkelZoeksuggesties.regels(p, c, '', []), [PRODUCTEN, CATEGORIEEN]);
  expect(r.soort).toBe('leeg');
  expect(r.snel.map((c) => c.name)).toEqual(['Meel & bakken', 'Gereedschap']);
});

test('tikfout geeft "Bedoel je" met het juiste product', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(([p, c]) => window.WinkelZoeksuggesties.regels(p, c, 'rijsmadje', []), [PRODUCTEN, CATEGORIEEN]);
  expect(r.soort).toBe('treffers');
  expect(r.items[0].name).toBe('Rijsmandje van riet');
  expect(r.bedoeld).toBe('Rijsmandje van riet');
});

test('synoniem van de bakker vindt het product', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate(
    ([p, c]) => window.WinkelZoeksuggesties.regels(p, c, 'zuurdesem', [['zuurdesem', 'desem']]),
    [PRODUCTEN, CATEGORIEEN]
  );
  expect(r.items.map((x) => x.name)).toContain('Roggedesem met roggemeel');
});

test('onzin geeft niets, één teken nog geen lijst', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(([p, c]) => [
    window.WinkelZoeksuggesties.regels(p, c, 'xqzv', []).soort,
    window.WinkelZoeksuggesties.regels(p, c, 'r', []).soort,
  ], [PRODUCTEN, CATEGORIEEN]);
  expect(uit).toEqual(['niets', 'kort']);
});

test('prijs met komma, zonder prijs leeg', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => [
    window.WinkelZoeksuggesties.euro('3.5'),
    window.WinkelZoeksuggesties.euro(null),
  ]);
  expect(uit).toEqual(['€ 3,50', '']);
});

test('zoekterm met HTML komt als tekst in de lijst, nooit als opmaak', async ({ page }) => {
  await page.goto('/');
  await page.setContent(`
    <form data-winkel-zoek action="/assortiment/" data-producten="/p" data-categorieen="/c">
      <input name="zoek" aria-expanded="false">
      <div data-zoek-lijst hidden></div>
    </form>`);
  await page.route('**/p', (route) => route.fulfill({ json: [] }));
  await page.route('**/c', (route) => route.fulfill({ json: { categories: [] } }));
  for (const f of ['winkel-zoeker', 'winkel-zoeksuggesties']) {
    await page.addScriptTag({ url: `http://127.0.0.1:8123/static/js/webshop/${f}.js` });
  }
  await page.fill('input[name="zoek"]', '<img src=x onerror=alert(1)>');
  await expect(page.locator('[data-zoek-lijst]')).toBeVisible();
  expect(await page.locator('[data-zoek-lijst] img').count()).toBe(0);
  await expect(page.locator('[data-zoek-lijst]')).toContainText('<img src=x onerror=alert(1)>');
});
