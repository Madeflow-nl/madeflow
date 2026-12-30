// Browser-unit-tests voor de kaart "Over dit recept" in de bekijkstand
// (static/js/sheets/recipe-detail/over.js, commitplan recept_versies R3).

const { test, expect } = require('@playwright/test');

const KOP = '/static/js/sheets/recipe-detail/kop.js';
const OVER = '/static/js/sheets/recipe-detail/over.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

// Zondagsbrood (kopie): 817 g na bakken, 15% bakkerij-standaard verlies. De getallen van kop en
// "Over" komen van het rekenblad van de server (`rekenbladKop`, R9a).
const BROOD = {
  versiesAan: true, recipeId: 396, batchInvoer: false, houdVoorraad: false, uitgang: 'verkoop',
  _stuksgewichtIngevuld: true, rekenbladKop: { deeg: 939.55, aantal: 1, stuk: 817, afwegen: 939.55, factor: 1 / 0.85 }, quantity: '1', productionLoss: '', tenantProductionLoss: '15', bakeLoss: '', tenantBakeLoss: '0',
  lastDetail: { used_in: { recipes: [], products: [] }, linked_products: [{ id: 1 }] },
};

// Besluit productowner 9 dec 2026: alleen het recept; geen afwegen per stuk, na bakken of stuks per batch.
test('brood per stuk: deeg, verlies en hydratatie; geen afwegen, na bakken of batch', async ({ page }) => {
  const r = await page.evaluate(async ([kop, over, brood]) => {
    const k = await import(kop);
    const o = await import(over);
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => ({ percentage: '67.0' }), hydratatieTekst: () => '67' }, k.kopMixin, o.overMixin, brood);
    const batch = Object.assign({}, s, { quantity: '6', houdVoorraad: true, uitgang: 'verkoop', productionLoss: '10',
      rekenbladKop: { deeg: 5392.2, aantal: 6, stuk: 817, afwegen: 898.7, factor: 1 / 0.9 } });
    const nul = Object.assign({}, s, { productionLoss: 0, rekenbladKop: { deeg: 817, aantal: 1, stuk: 817, afwegen: 817, factor: 1 } });
    const leeg = Object.assign({}, s, { _heeftStuksgewicht: () => false });
    return { gewoon: s.overFeiten(), zes: batch.overFeiten(), nul: nul.overFeiten()[1], leeg: leeg.overFeiten() };
  }, [KOP, OVER, BROOD]);
  expect(r.gewoon).toEqual([
    ['Deeg', '940 g'], ['Verlies', '15% (bakkerij-standaard)'], ['Hydratatie', '67%'],
  ]);
  expect(r.zes).toEqual([
    ['Deeg', '5392 g'], ['Verlies', '10%'], ['Hydratatie', '67%'], ['Voorraad', 'bijgehouden, verkoop per stuk'],
  ]);
  // Een bewust ingevulde 0 is geen bakkerij-standaard; zonder stuksgewicht van het recept ook het deeg.
  expect(r.nul).toEqual(['Verlies', '0%']);
  expect(r.leeg).toEqual([['Deeg', '940 g'], ['Verlies', '15% (bakkerij-standaard)'], ['Hydratatie', '67%']]);
});

test('voordeeg: alleen het deeg, zonder verlies', async ({ page }) => {
  const r = await page.evaluate(async ([kop, over, brood]) => {
    const k = await import(kop);
    const o = await import(over);
    const detail = { used_in: { recipes: [{ id: 396 }], products: [] }, linked_products: [] };
    const s = Object.assign({ _heeftStuksgewicht: () => true, sideHydration: () => null }, k.kopMixin, o.overMixin, brood, { rekenbladKop: { deeg: 863.07, aantal: 1, stuk: 750.5, afwegen: 863.07, factor: 1 / 0.85 }, lastDetail: detail });
    return s.overFeiten();
  }, [KOP, OVER, BROOD]);
  expect(r).toEqual([['Deeg', '863 g']]);
});
