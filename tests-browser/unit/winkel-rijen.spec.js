// Browser-unit-test voor de rijen van de winkelweergave (static/js/webshop/winkel-rijen.js,
// docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const TABS = [
  { id: 'all', is_alles: true, name: 'Alles' },
  { id: 2, name: 'Meel' },
  { id: 1, name: 'Koffie' },
  { id: 3, name: 'Leeg' },
];
const PRODUCTEN = [
  { id: 10, name: 'Spelt', categories: [{ id: 2 }], category_orders: { 2: 2 } },
  { id: 11, name: 'Rogge', categories: [{ id: 2 }], category_orders: { 2: 1 } },
  { id: 12, name: 'Tarwe', categories: [{ id: 2 }], webshop_order: 5 },
  { id: 13, name: 'Haver', categories: [{ id: 2 }] },
  { id: 20, name: 'Bonen', categories: [{ id: 1 }, { id: 2 }], category_orders: { 2: 0 } },
];

async function laad(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/winkel-rijen.js' });
}

test('een rij per categorie in tab-volgorde, zonder Alles en lege categorieën', async ({ page }) => {
  await laad(page);
  const rijen = await page.evaluate(([t, p]) => window.WinkelRijen.rijen(t, p).map(
    (r) => [r.name, r.products.map((x) => x.name), r.klein]
  ), [TABS, PRODUCTEN]);
  expect(rijen).toEqual([
    ['Meel', ['Bonen', 'Rogge', 'Spelt', 'Tarwe', 'Haver'], false],
    ['Koffie', ['Bonen'], true],
  ]);
});

test('drie of minder producten is een klein raster', async ({ page }) => {
  await laad(page);
  const klein = await page.evaluate((p) => window.WinkelRijen.rijen(
    [{ id: 2, name: 'Meel' }], p.slice(0, 3)
  )[0].klein, PRODUCTEN);
  expect(klein).toBe(true);
});

test('stand: past al, begin, midden en eind', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => [
    window.WinkelRijen.stand(0, 500, 500),
    window.WinkelRijen.stand(0, 1000, 400),
    window.WinkelRijen.stand(300, 1000, 400),
    window.WinkelRijen.stand(599, 1000, 400),
  ]);
  expect(uit).toEqual([
    { pastAl: true, aanEind: true, nietBegin: false },
    { pastAl: false, aanEind: false, nietBegin: false },
    { pastAl: false, aanEind: false, nietBegin: true },
    { pastAl: false, aanEind: true, nietBegin: true },
  ]);
});

test('pijl rechts schuift 80% op en zet de klassen', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(async () => {
    document.body.innerHTML =
      '<section class="winkel-rij"><button class="winkel-stuiter" data-dir="1"></button>' +
      '<div class="winkel-rij__baan" style="width:400px;overflow-x:auto;display:flex">' +
      '<div style="flex:none;width:1000px;height:10px"></div></div></section>';
    const sec = document.querySelector('.winkel-rij');
    window.matchMedia = () => ({ matches: true });
    window.WinkelRijen.rijInit(sec);
    const voor = [...sec.classList];
    sec.querySelector('.winkel-stuiter').click();
    await new Promise((r) => setTimeout(r, 50));
    return { voor, links: sec.querySelector('.winkel-rij__baan').scrollLeft, na: [...sec.classList] };
  });
  expect(uit.voor).toEqual(['winkel-rij']);
  expect(uit.links).toBe(320);
  expect(uit.na).toEqual(['winkel-rij', 'niet-begin']);
});

test('aantal: enkelvoud en meervoud als hele tekst', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => [0, 1, 2].map(window.WinkelRijen.aantal));
  expect(uit).toEqual(['0 producten', '1 product', '2 producten']);
});

test('kiloprijs: alleen met gewicht, bij varianten van de goedkoopste', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => {
    const k = window.WinkelRijen.kilo;
    return [
      k({ price: '3.45', weight_grams: 500 }),
      k({ price: '3.45', weight_grams: 500, weight_display: '± 500 g' }),
      k({ price: '12.50' }),
      k({ price: '10.50', variants: [
        { price: '42.50', weight_grams: 1000, weight_display: '1 kg' },
        { price: '10.50', weight_grams: 250, weight_display: '250 g' },
      ] }),
      k({ price: '10.50', variants: [{ price: '10.50' }, { price: '20.00', weight_grams: 500 }] }),
      k({ price: '8.00', weight_grams: 2000, variants: [{ price: '8.00' }] }),
    ];
  });
  expect(uit).toEqual([
    '500 g · €\u00a06,90/kg',
    '± 500 g · €\u00a06,90/kg',
    '',
    '250 g · €\u00a042,00/kg',
    '',
    '2 kg · €\u00a04,00/kg',
  ]);
});

test('vaak gekozen: populair eerst, alleen te koop en met foto, aangevuld', async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/winkel-mandje.js' });
  const uit = await page.evaluate(() => {
    const P = [
      { id: 1, name: 'Zonder foto' },
      { id: 2, name: 'Op', image: 'a.jpg', badge_type: 'soldout' },
      { id: 3, name: 'Brood', image: 'b.jpg' },
      { id: 4, name: 'Koffie', image: 'c.jpg' },
      { id: 5, name: 'Niet vandaag', image: 'd.jpg', is_available: false },
      { id: 6, name: 'Meel', image: 'e.jpg' },
    ];
    const v = window.WinkelMandje.vaakGekozen;
    return [v(P, [4, 2, 1], 2), v(P, [], 2), v(P, [6, 4, 3], 2), v([], [1], 2)].map((l) => l.map((p) => p.name));
  });
  expect(uit).toEqual([['Koffie', 'Brood'], ['Brood', 'Koffie'], ['Meel', 'Koffie'], []]);
});

test('vensterknop: bedrag van het gekozen formaat maal aantal', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => {
    const k = window.WinkelRijen.vensterKnop;
    const koffie = { variants: [{ price: '10.50' }, { price: '42.50' }] };
    return [
      k({ price: '3.45' }, null, 6.9),
      k(koffie, null, 0),
      k(koffie, koffie.variants[1], 85),
      k({ is_available: false }, null, 3),
      k({ badge_type: 'soldout' }, null, 3),
    ].map((t) => t.replace(/ /g, ' '));
  });
  expect(uit).toEqual(['In mandje · € 6,90', 'Kies een formaat', 'In mandje · € 85,00', 'Niet beschikbaar', 'Uitverkocht']);
});

test('kiloprijs in het venster volgt het gekozen formaat', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => {
    const k = window.WinkelRijen.kiloVenster;
    const p = { price: '10.50', variants: [{ price: '10.50', weight_grams: 250 }, { price: '30.00', weight_grams: 1000 }] };
    return [k(p, null), k(p, p.variants[1]), k(null, null)].map((t) => t.replace(/ /g, ' '));
  });
  expect(uit).toEqual(['250 g · € 42,00/kg', '1 kg · € 30,00/kg', '']);
});
