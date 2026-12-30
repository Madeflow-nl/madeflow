// Browser-unit-tests voor binnenkomst en bekijkstand van het recept-detail-scherm
// (static/js/sheets/recipe-detail/binnenkomst.js, commitplan recept_versies R2).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/binnenkomst.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('bekijkstand alleen met de schakelaar aan, op een bestaand recept, zonder proef', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const basis = { versiesAan: true, recipeId: 396, nieuweProefNaam: '', openVersie: null };
    return {
      gewoon: m.isLeesStand(basis),
      schakelaarUit: m.isLeesStand(Object.assign({}, basis, { versiesAan: false })),
      nieuwRecept: m.isLeesStand(Object.assign({}, basis, { recipeId: null })),
      naamKlaar: m.isLeesStand(Object.assign({}, basis, { nieuweProefNaam: 'meer water' })),
      proefOpen: m.isLeesStand(Object.assign({}, basis, { openVersie: { status: 'proef' } })),
      eerdereVersie: m.isLeesStand(Object.assign({}, basis, { openVersie: { status: 'eerder' } })),
    };
  }, MOD);
  expect(r).toEqual({ gewoon: true, schakelaarUit: false, nieuwRecept: false, naamKlaar: false, proefOpen: false, eerdereVersie: true });
});

test('verder met: alleen proeven, nieuwste eerst', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return m.openProeven([
      { id: 1, status: 'in_gebruik', nummer: 1 },
      { id: 2, status: 'proef', nummer: 2 },
      { id: 3, status: 'gepland', nummer: 3 },
      { id: 4, status: 'proef', nummer: 4 },
    ]).map((v) => v.id);
  }, MOD);
  expect(r).toEqual([4, 2]);
});

// Klikproef 11 dec 2026, punt 12 (Ruben L1, 7 dec): het venster "v4 is in gebruik. Wat wil je
// doen?" kwam bij elke opening. Het recept opent nu in de bekijkstand; Wijzigen opent het venster.
test('openen zonder venster in bekijkstand; Wijzigen opent het venster met de proeven', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const versies = [{ id: 7, status: 'proef', nummer: 3, naam: 'KG keuze b' }, { id: 6, status: 'in_gebruik', nummer: 4 }];
    const s = m.binnenkomstState({ versiesAan: true, recipeId: 1625, openVersie: null, versies });
    Object.assign(s, m.binnenkomstMixin);
    s._binnenkomstNaLaden();
    const geopend = { venster: s.binnenkomstOpen, lees: s.inLeesStand() };
    s.wijzigen();
    const naWijzigen = { venster: s.binnenkomstOpen, verder: s.proevenOmVerderTeGaan().map((p) => p.naam) };
    s.binnenkomstNaam = '  meer water ';
    s.kiesNieuweProef();
    return { geopend, naWijzigen, naam: s.nieuweProefNaam, lees: s.inLeesStand(), venster: s.binnenkomstOpen };
  }, MOD);
  expect(r).toEqual({
    geopend: { venster: false, lees: true },
    naWijzigen: { venster: true, verder: ['KG keuze b'] },
    naam: 'meer water',
    lees: false,
    venster: false,
  });
});

// Sessie Film, 7 dec 2026 (bevinding 17): na Opslaan van een nieuw recept kwam meteen het venster
// "v1 is in gebruik. Wat wil je doen?". Het scherm opent nu zoals na Bekijken, zonder venster.
test('net aangemaakt (?aangemaakt=1): geen venster, de parameter gaat uit de adresbalk', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    window.history.replaceState(null, '', window.location.pathname + '?aangemaakt=1');
    const s = m.binnenkomstState({ versiesAan: true, recipeId: 501, openVersie: null, versies: [], lastDetail: {} });
    Object.assign(s, m.binnenkomstMixin);
    s._binnenkomstNaLaden();
    const net = { open: s.binnenkomstOpen, lees: s.inLeesStand(), zoek: window.location.search };
    s.wijzigen();
    return { net, naWijzigen: s.binnenkomstOpen };
  }, MOD);
  expect(r).toEqual({ net: { open: false, lees: true, zoek: '' }, naWijzigen: true });
});

// Koude blik c0fc9a58e (laag): een oude "Variant maken"-URL op een recept dat intussen gebruikt
// wordt, sloeg live op. Alleen een ongebruikt recept (geen versie, geen product, niet in een ander
// recept) start als verse variant.
test('?variant=nieuw: alleen een ongebruikt recept slaat live op', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const open = (versies, detail) => {
      window.history.replaceState(null, '', window.location.pathname + '?variant=nieuw');
      const s = m.binnenkomstState({ versiesAan: true, recipeId: 937, openVersie: null, versies, lastDetail: detail });
      Object.assign(s, m.binnenkomstMixin);
      s._binnenkomstNaLaden();
      return { vers: s.verseVariant, venster: s.binnenkomstOpen, lees: s.inLeesStand(), zoek: window.location.search };
    };
    const leeg = { linked_products: [], used_in: { recipes: [], products: [] } };
    return {
      vers: open([], leeg),
      metVersie: open([{ id: 1, status: 'in_gebruik', nummer: 1 }], leeg),
      metProduct: open([], { linked_products: [{ id: 3 }], used_in: { recipes: [] } }),
      inRecept: open([], { linked_products: [], used_in: { recipes: [{ id: 5, rol: 'voorbereiding' }] } }),
      puur: [m.isOngebruikt([], null), m.isOngebruikt(null, leeg), m.isOngebruikt([{ id: 1 }], leeg)],
    };
  }, MOD);
  expect(r.vers).toEqual({ vers: true, venster: false, lees: false, zoek: '' });
  const gewoon = { vers: false, venster: false, lees: true, zoek: '' };
  expect(r.metVersie).toEqual(gewoon);
  expect(r.metProduct).toEqual(gewoon);
  expect(r.inRecept).toEqual(gewoon);
  expect(r.puur).toEqual([true, true, false]);
});
