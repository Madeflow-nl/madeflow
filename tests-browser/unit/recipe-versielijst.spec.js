// Browser-unit-tests voor de versielijst en de wijzigingszinnen (versies.js, ADR-0023, B9).

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/versies.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('volgorde: proeven, gepland, in gebruik, eerder; nieuwste boven', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return m.versieStappen([
      { id: 1, nummer: 1, status: 'eerder' },
      { id: 2, nummer: 2, status: 'in_gebruik' },
      { id: 3, nummer: 3, status: 'proef' },
      { id: 4, nummer: 4, status: 'gepland' },
      { id: 5, nummer: 5, status: 'proef' },
      { id: 6, nummer: 6, status: 'weggegooid' },
    ], 3).map((v) => [v.id, v.staat, v.isOpen]);
  }, MOD);
  expect(r).toEqual([[5, 'upcoming', false], [3, 'upcoming', true], [4, 'upcoming', false], [2, 'current', false], [1, 'done', false]]);
});

test('wijzigingszinnen: maat, erbij, eraf, receptveld, vlag, stappen', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      { soort: 'regel', naam: 'Water', veld: 'maat', oud: '70.00', nieuw: '72.00', eenheid: '%' },
      { soort: 'regel', naam: 'Zout', veld: 'aanwezig', oud: null, nieuw: '2.00', eenheid: '%' },
      { soort: 'koppeling', naam: 'Desem', veld: 'aanwezig', oud: '939.00', nieuw: null, eenheid: 'g' },
      { soort: 'recept', naam: '', veld: 'batch_g', oud: '6500.00', nieuw: '6566.10', eenheid: '' },
      { soort: 'recept', naam: '', veld: 'production_loss', oud: '15.00', nieuw: null, eenheid: '' },
      { soort: 'regel', naam: 'Water', veld: 'is_weekwater', oud: false, nieuw: true, eenheid: '' },
      { soort: 'stappen', naam: '', veld: 'stappen', oud: null, nieuw: null, eenheid: '' },
    ].map(m.wijzigingZin);
  }, MOD);
  expect(r).toEqual([
    'Water 70 → 72 %',
    '+ Zout 2 %',
    '− Desem',
    'batch 6,500 kg → 6,566 kg',
    'productieverlies 15 % → standaard',
    'Water: weekwater aan',
    'bereiding gewijzigd',
  ]);
});

test('korte datum in de paginataal, leeg zonder datum', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [m.datumKort('2026-11-28', 'nl'), m.datumKort('2026-11-26T08:10:10+00:00', 'en'), m.datumKort(null, 'nl')];
  }, MOD);
  expect(r).toEqual(['28 nov', 'Nov 26', '']);
});

test('zijkolom: nieuwe proef staat bovenaan als niet opgeslagen, oudere versies dicht', async ({ page }) => {
  // Wens de productowner 5 dec 2026: de nieuwe proef staat er meteen, en alleen de actieve versie is open.
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const versies = [
      { id: 1, nummer: 1, status: 'eerder', wijzigingen: [{ soort: 'stappen' }] },
      { id: 2, nummer: 2, status: 'in_gebruik', wijzigingen: [{ soort: 'stappen' }] },
      { id: 3, nummer: 3, status: 'proef', naam: 'meer water', wijzigingen: [{ soort: 'stappen' }] },
    ];
    const kort = (l) => l.map((v) => [v.id, v.uitgeklapt, !!v.nietOpgeslagen]);
    return {
      bekijken: kort(m.versieLijstScherm(versies, {})),
      nieuw: m.versieLijstScherm(versies, { nieuweNaam: 'vk', basisNummer: 2 })
        .map((v) => [v.id, v.naam, v.uitgeklapt, !!v.nietOpgeslagen, v.basis_nummer]),
      inProef: kort(m.versieLijstScherm(versies, { openId: 3, dirty: true })),
      gewisseld: kort(m.versieLijstScherm(versies, { openId: 3, wissel: { 1: true, 3: true } })),
    };
  }, MOD);
  expect(r.bekijken).toEqual([[3, false, false], [2, true, false], [1, false, false]]);
  expect(r.nieuw).toEqual([
    ['nieuw', 'vk', true, true, 2], [3, 'meer water', false, false, undefined],
    [2, undefined, false, false, undefined], [1, undefined, false, false, undefined],
  ]);
  expect(r.inProef).toEqual([[3, true, true], [2, false, false], [1, false, false]]);
  expect(r.gewisseld).toEqual([[3, false, false], [2, false, false], [1, true, false]]);
});
