// Browser-unit-test voor de zoekbalk van de winkelweergave
// (static/js/webshop/winkel-zoekbalk.js, docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const TABS = [{ id: 'all', is_alles: true, name: 'Alles' }, { id: 2, name: 'Brood', slug: 'brood' }];
const PRODUCTEN = [
  { id: 1, name: 'Desembrood', categories: [{ id: 2, name: 'Brood' }] },
  { id: 2, name: 'Roggebrood', categories: [{ id: 2, name: 'Brood' }] },
];

async function laad(page) {
  await page.goto('/');
  for (const f of ['winkel-zoeker', 'winkel-zoekbalk', 'winkel-categorievak']) {
    await page.addScriptTag({ url: `/static/js/webshop/${f}.js` });
  }
}

// Een winkelWeergave()-component met de velden die webshop() anders levert.
function maakComponent(tabs, producten) {
  window.WinkelRijen = { naarBoven: () => {} };
  const w = Object.assign(
    { categories: tabs.filter((t) => !t.is_alles), products: producten, selectedCategory: null, $refs: {} },
    window.winkelWeergave()
  );
  w.tabItems = () => tabs;
  w.geopend = null;
  w.openDetailPanel = (p) => { w.geopend = p.name; };
  return w;
}

test('markeer splitst de naam rond het eerste zoekwoord', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => [
    window.WinkelZoekbalk.markeerDelen('Desembrood', 'BROOD'),
    window.WinkelZoekbalk.markeerDelen('Desembrood', 'xyz'),
    window.WinkelZoekbalk.markeerDelen('<b>', 'b'),
  ]);
  expect(uit).toEqual([['Desem', 'brood', ''], ['Desembrood', '', ''], ['<', 'b', '>']]);
});

test('Enter zonder keuze toont alle resultaten, met keuze opent het product', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(([t, p, maak]) => {
    const w = (new Function('return ' + maak))()(t, p);
    w.q = 'brood';
    w.zoekOpen = true;
    const opties = w.zoekOpties().map((o) => o.type);
    w.kiesOptie(-1);
    const resultaat = [w.zoekResultaat, w.zoekOpen];
    w.kiesOptie(1);
    const product = w.geopend;
    w.kiesOptie(0);
    return { opties, resultaat, product, cat: [w.selectedCategory, w.q, w.zoekResultaat] };
  }, [TABS, PRODUCTEN, maakComponent.toString()]);
  expect(uit.opties).toEqual(['cat', 'p', 'p']);
  expect(uit.resultaat).toEqual(['brood', false]);
  expect(uit.product).toBe('Desembrood');
  expect(uit.cat).toEqual([2, '', '']);
});

test('?zoek= zonder treffers opent de suggesties, met treffers de resultaten', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(([t, p, maak]) => {
    const fabriek = (new Function('return ' + maak))();
    const res = [];
    for (const zoek of ['rogge', 'xyzq']) {
      history.replaceState({}, '', '/?zoek=' + zoek);
      const w = fabriek(t, p);
      w.init();
      res.push([w.q, w.zoekResultaat, w.zoekOpen]);
    }
    return res;
  }, [TABS, PRODUCTEN, maakComponent.toString()]);
  expect(uit).toEqual([['rogge', 'rogge', false], ['xyzq', '', true]]);
});

test('pijltjes blijven binnen de lijst', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(([t, p, maak]) => {
    const w = (new Function('return ' + maak))()(t, p);
    w.q = 'brood';
    const stappen = [];
    for (const s of [1, 1, 1, 1, -1, -1, -1, -1]) { w.pijl(s); stappen.push(w.actief); }
    return stappen;
  }, [TABS, PRODUCTEN, maakComponent.toString()]);
  expect(uit).toEqual([0, 1, 2, 2, 1, 0, -1, -1]);
});

test('niets gevonden: chips met 2 producten en de categorie van de eerste', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(([t]) => {
    const ps = [{ id: 7, name: 'Rogge', categories: [{ id: 2 }] }, { id: 8, name: 'Spelt', categories: [] }];
    return [
      window.WinkelZoekbalk.suggesties(ps, t).map((s) => s.naam),
      window.WinkelZoekbalk.suggesties([], t).map((s) => s.naam),
      window.WinkelZoekbalk.suggesties([], [{ id: 'all', is_alles: true }]).map((s) => s.naam),
    ];
  }, [TABS]);
  expect(uit).toEqual([['Rogge', 'Spelt', 'Brood'], ['Brood'], []]);
});
