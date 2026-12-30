// Browser-unit-test voor de zoeklogica van de winkelweergave
// (static/js/webshop/winkel-zoeker.js, docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const TABS = [
  { id: 'all', is_alles: true, name: 'Alles' },
  { id: 1, name: 'Meel & bakken' },
  { id: 2, name: 'Brood' },
];
const PRODUCTEN = [
  { id: 1, name: 'Speltbloem', categories: [{ id: 1, name: 'Meel & bakken' }], tags: [] },
  { id: 2, name: 'Desembrood', categories: [{ id: 2, name: 'Brood' }], tags: [] },
  { id: 3, name: 'Roggebrood', categories: [{ id: 2, name: 'Brood' }], tags: ['Volkoren'] },
  { id: 4, name: 'Bakpoeder', categories: [{ id: 1, name: 'Meel & bakken' }], short_description: 'Voor cake en koek' },
  { id: 5, name: 'Crème brûlée', categories: [], tags: [] },
];
const SYN = [['desem', 'zuurdesem']];

async function zoek(page, q, syn) {
  return page.evaluate(([p, t, query, s]) => {
    const r = window.WinkelZoeker.zoek(p, t, query, s);
    return { prods: r.prods.map((x) => x.name), cats: r.cats.map((c) => [c.name, c.aantal]), bedoeld: r.bedoeld };
  }, [PRODUCTEN, TABS, q, syn || SYN]);
}

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/winkel-zoeker.js' });
});

test('tikfout: spelr vindt Speltbloem met Bedoel je', async ({ page }) => {
  expect(await zoek(page, 'spelr')).toEqual({ prods: ['Speltbloem'], cats: [], bedoeld: 'Speltbloem' });
});

test('synoniem uit de instelling: zuurdesem vindt Desembrood', async ({ page }) => {
  const r = await zoek(page, 'zuurdesem');
  expect(r.prods).toEqual(['Desembrood']);
  expect(r.bedoeld).toBe('');
  expect((await zoek(page, 'zuurdesem', [])).prods).toEqual([]);
});

test('categorietreffer met aantal, en producten uit die categorie', async ({ page }) => {
  const r = await zoek(page, 'brood');
  expect(r.cats).toEqual([['Brood', 2]]);
  expect(r.prods).toEqual(['Desembrood', 'Roggebrood']);
});

test('tags en omschrijving tellen mee, accenten niet', async ({ page }) => {
  expect((await zoek(page, 'volkoren')).prods).toEqual(['Roggebrood']);
  expect((await zoek(page, 'cake')).prods).toEqual(['Bakpoeder']);
  expect((await zoek(page, 'creme')).prods).toEqual(['Crème brûlée']);
});

test('niets gevonden en te kort', async ({ page }) => {
  expect(await zoek(page, 'xyzq')).toEqual({ prods: [], cats: [], bedoeld: '' });
  expect(await zoek(page, 'd')).toEqual({ prods: [], cats: [], bedoeld: '' });
  expect(await zoek(page, 'de')).toEqual({ prods: [], cats: [], bedoeld: '' });
});

test('damerau: verwisselde buren tellen als één fout', async ({ page }) => {
  const d = await page.evaluate(() => [window.WinkelZoeker.afstand('desme', 'desem'), window.WinkelZoeker.afstand('abc', 'abc')]);
  expect(d).toEqual([1, 0]);
});

// Slim zoeken (7 okt 2026): geen letters midden in een woord, wel begin en eind van een
// samenstelling, en enkelvoud/meervoud.
const WINKEL = [
  { id: 11, name: 'Basmatirijst', categories: [], tags: [] },
  { id: 12, name: 'Beslagkom roestvrijstaal, 1,4 liter', categories: [], tags: [] },
  { id: 13, name: 'Zwarte bonen', categories: [], tags: [] },
  { id: 14, name: 'Nierbonen (kidneybonen)', categories: [], tags: [] },
  { id: 15, name: 'Zonnebloempitten', categories: [], tags: [] },
  { id: 16, name: 'Tarwebloem', categories: [], tags: [] },
  { id: 17, name: 'Roggemeel', categories: [], tags: [] },
  { id: 18, name: 'Walnoten', categories: [], tags: [] },
  { id: 19, name: 'Pompoenpitten', categories: [], tags: [] },
];

async function zoekWinkel(page, q) {
  return page.evaluate(([p, query]) => window.WinkelZoeker.zoek(p, [], query, []).prods.map((x) => x.name), [WINKEL, q]);
}

test('geen treffer midden in een woord: rijst niet in roestvrijstaal, bloem niet in zonnebloem', async ({ page }) => {
  expect(await zoekWinkel(page, 'rijst')).toEqual(['Basmatirijst']);
  expect(await zoekWinkel(page, 'bloem')).toEqual(['Tarwebloem']);
});

test('begin en eind van een samenstelling tellen, het eind zwaarder', async ({ page }) => {
  const extra = WINKEL.concat([{ id: 20, name: 'Bloemenhoning', categories: [], tags: [] }]);
  const bloem = await page.evaluate(([p]) => window.WinkelZoeker.zoek(p, [], 'bloem', []).prods.map((x) => x.name), [extra]);
  expect(bloem).toEqual(['Tarwebloem', 'Bloemenhoning']);
  expect(await zoekWinkel(page, 'meel')).toEqual(['Roggemeel']);
  expect(await zoekWinkel(page, 'zonne')).toEqual(['Zonnebloempitten']);
  expect(await zoekWinkel(page, 'pitten')).toEqual(['Pompoenpitten', 'Zonnebloempitten']);
});

test('enkelvoud en meervoud vinden elkaar', async ({ page }) => {
  expect(await zoekWinkel(page, 'boon')).toEqual(['Zwarte bonen', 'Nierbonen (kidneybonen)']);
  expect(await zoekWinkel(page, 'walnoot')).toEqual(['Walnoten']);
  expect(await zoekWinkel(page, 'pit')).toEqual(['Pompoenpitten', 'Zonnebloempitten']);
  expect(await zoekWinkel(page, 'mand')).toEqual([]);
  const s = await page.evaluate(() => ['bonen', 'boon', 'noten', 'noot', 'zaden', 'zaad', 'pitten'].map(window.WinkelZoeker.stam));
  expect(s).toEqual(['bon', 'bon', 'not', 'not', 'zad', 'zad', 'pit']);
});

// Koude blik 7 okt: tags tellen als naam, en lagere treffers komen erachter in plaats van weg te vallen.
test('tag telt als naam en lagere treffers komen erachter', async ({ page }) => {
  const P = [
    { id: 31, name: 'Vegan kaneelbol', categories: [], tags: [] },
    { id: 32, name: 'Speltbol', categories: [], tags: ['vegan'] },
    { id: 33, name: 'Glutenvrij brood', categories: [], tags: [] },
    { id: 34, name: 'Rijstbrood', categories: [], tags: [], description: 'Dit brood is glutenvrij.' },
    { id: 35, name: 'Koffiefilters', categories: [], tags: [] },
    { id: 36, name: 'Colombia', categories: [{ id: 9, name: 'Koffie van BOOT' }], tags: [] },
    { id: 37, name: 'Boerenkaasstengel', categories: [], tags: [] },
    { id: 38, name: 'Basmatirijst', categories: [], tags: [] },
    { id: 39, name: 'Beslagkom roestvrijstaal', categories: [], tags: [] },
  ];
  const z = (q) => page.evaluate(([p, query]) => window.WinkelZoeker.zoek(p, [], query, []).prods.map((x) => x.name), [P, q]);
  expect(await z('vega')).toEqual(['Vegan kaneelbol', 'Speltbol']);
  expect(await z('glutenvrij')).toEqual(['Glutenvrij brood', 'Rijstbrood']);
  expect(await z('koffie')).toEqual(['Koffiefilters', 'Colombia']);
  expect(await z('kaas')).toEqual(['Boerenkaasstengel']);
  expect(await z('rijst')).toEqual(['Basmatirijst', 'Rijstbrood']);
});

test('wat het product ís komt bovenaan, synoniem onder directe treffer', async ({ page }) => {
  const P = [
    { id: 41, name: 'Bakkerszeef voor bloem en meel, 41 cm', categories: [], tags: [] },
    { id: 42, name: 'Roggemeel', categories: [], tags: [] },
    { id: 43, name: 'Schoonmaakborstel voor rijsmandjes', categories: [], tags: [] },
    { id: 44, name: 'Rijsmandje van riet, rond 24 cm', categories: [], tags: [] },
    { id: 45, name: 'Amandelen met vel', categories: [], tags: [] },
    { id: 46, name: 'Walnoten', categories: [], tags: [] },
  ];
  const z = (q, syn) => page.evaluate(([p, query, s]) => window.WinkelZoeker.zoek(p, [], query, s).prods.map((x) => x.name), [P, q, syn || []]);
  expect(await z('meel')).toEqual(['Roggemeel', 'Bakkerszeef voor bloem en meel, 41 cm']);
  expect(await z('mand')).toEqual(['Rijsmandje van riet, rond 24 cm', 'Schoonmaakborstel voor rijsmandjes']);
  expect(await z('noot', [['noten', 'walnoten', 'amandelen']])).toEqual(['Walnoten', 'Amandelen met vel']);
});

// COMMIT_46: zoeken per taal. De naam blijft letterlijk (eigennaam); de uitleg is vertaald.
const VERTAALD = [
  { id: 7, name: 'Pain aux céréales', categories: [{ id: 2, name: 'Pain' }], short_description: 'Pain au levain avec graines' },
  { id: 8, name: 'Roggebrood', categories: [{ id: 2, name: 'Pain' }], short_description: 'Pain de seigle' },
];

async function zoekIn(page, q, taal) {
  return page.evaluate(([p, query, t]) => {
    return window.WinkelZoeker.zoek(p, [], query, [], t).prods.map((x) => x.name);
  }, [VERTAALD, q, taal]);
}

test('FR-zoekterm en NL-bronnaam vinden hetzelfde product', async ({ page }) => {
  expect(await zoekIn(page, 'graines', 'fr')).toEqual(['Pain aux céréales']);
  expect((await zoekIn(page, 'cereales', 'fr'))[0]).toBe('Pain aux céréales');
  expect((await zoekIn(page, 'roggebrood', 'fr'))[0]).toBe('Roggebrood');
});

test('geen Nederlandse stamregels buiten het Nederlands', async ({ page }) => {
  const stam = (w, t) => page.evaluate(([x, y]) => {
    window.WinkelZoeker.zoek([], [], 'xx', [], y);
    return window.WinkelZoeker.stam(x);
  }, [w, t]);
  expect(await stam('mandje', 'nl')).toBe('mand');
  expect(await stam('mandje', 'fr')).toBe('mandje');
  expect(await stam('broden', 'de')).toBe('broden');
  expect(await stam('breads', 'en')).toBe('bread');
});

test('stopwoorden volgen de paginataal', async ({ page }) => {
  // "de" is in het Frans een stopwoord, in het Duits niet.
  expect((await zoekIn(page, 'pain de seigle', 'fr'))[0]).toBe('Roggebrood');
});
