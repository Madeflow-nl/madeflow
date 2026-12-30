// Browser-unit-tests voor het versiepaneel, het datumvenster en de vergelijkkolom
// (static/js/sheets/recipe-detail/versie-paneel.js, ADR-0023, PLAN_RECEPT_VERSIES B8c/B10/B11).

const { test, expect } = require('@playwright/test');

const DATUM = '/static/js/sheets/recipe-detail/versie-datum.js';
const VGL = '/static/js/sheets/recipe-detail/versie-vergelijk.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('datumkeuze: vandaag eerst, dan veertien dagen; de dag ervoor over een maandgrens', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const opties = m.datumOpties(new Date(2026, 10, 26, 9), 'nl');
    return [opties.length, opties[0].waarde, opties[1].waarde, opties[5].waarde, m.dagErvoor('2026-12-01')];
  }, DATUM);
  expect(r).toEqual([15, '', '2026-11-27', '2026-12-01', '2026-11-30']);
});

test('vergelijkgram per regel en per onderdeel, op de batch van het scherm', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const meting = {
      aantal: 10,
      regels: [{ recept_id: 5, naam: 'Zout', gram: '70' }, { recept_id: 6, naam: 'Zout', gram: '3' }],
      onderdelen: { 6: '400' },
    };
    return [
      m.vergelijkGram(meting, 5, 'Zout', 1),
      m.vergelijkGram(meting, 6, 'Zout', 20),
      m.vergelijkGram(meting, 5, 'Water', 1),
      m.vergelijkOnderdeel(meting, 6, 5),
      m.vergelijkOnderdeel(meting, 9, 5),
    ];
  }, VGL);
  expect(r).toEqual([7, 6, null, 200, null]);
});

test('vergelijkgram op de kuip van het scherm: het doeldeeg wint van het aantal stuks', async ({ page }) => {
  // COMMIT_6 (PLAN_RECEPT_BATCHGEWICHT): een kuip van 50 kg is 54,35 broden. Schaalde de kolom op
  // hele stuks, dan kreeg elke regel een verschil-pil zonder dat er iets gewijzigd was.
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const meting = {
      aantal: 12,
      totaal_deeg: '25050.00',
      regels: [{ recept_id: 5, naam: 'Bloem', gram: '15000' }],
      onderdelen: { 6: '400' },
    };
    return [
      m.vergelijkGram(meting, 5, 'Bloem', 54, 50100),
      m.vergelijkOnderdeel(meting, 6, 54, 50100),
      // Zonder doeldeeg op het scherm of in de meting blijft de oude schaal op aantal gelden.
      m.vergelijkGram(meting, 5, 'Bloem', 24),
      m.vergelijkGram({ ...meting, totaal_deeg: undefined }, 5, 'Bloem', 24, 50100),
    ];
  }, VGL);
  expect(r).toEqual([30000, 800, 30000, 30000]);
});

test('verschil-pil met teken, en geen pil voor afrondingsruis', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    return [
      m.verschilTekst(14, 12),
      m.verschilTekst(10, 12.4),
      m.verschilTekst(390, 390.4),
      m.verschilTekst(0.4, 0.2),
      m.verschilTekst(null, 3),
    ];
  }, VGL);
  // R6: onder 20 g één decimaal, dus 12,4 blijft 12,4.
  expect(r).toEqual(['+2', '−2,4', '', '+0,2', '']);
});

test('wijziging met grammen leest in grammen zoals het scherm', async ({ page }) => {
  // Testbakkerij 26 nov 2026: "Zout 2,95 → 3,44 %" terwijl de bakker 7 → 8 g typte.
  const r = await page.evaluate(async () => {
    const { wijzigingZin } = await import('/static/js/sheets/recipe-detail/versies.js');
    return [
      wijzigingZin({ soort: 'regel', naam: 'Zout', veld: 'maat', oud: '2.95', nieuw: '3.44', eenheid: '%', gram_oud: '6.84', gram_nieuw: '8.00' }),
      wijzigingZin({ soort: 'regel', naam: 'Zout', veld: 'maat', oud: '2.95', nieuw: '3.44', eenheid: '%' }),
    ];
  });
  expect(r).toEqual(['Zout 6,8 g → 8 g', 'Zout 2,95 → 3,44 %']);
});

test('herleidbaarheid: bakdagen en stuks per versie, of nog niets gemeld', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { gebakkenVakjes } = await import('/static/js/sheets/recipe-detail/versie-paneel.js');
    return [
      gebakkenVakjes({ dagen: 3, stuks: 120, laatste: '2026-11-24' }).map((v) => v[1]),
      gebakkenVakjes({ dagen: 1, stuks: 5, laatste: '2026-11-24' })[0][1],
      gebakkenVakjes({ dagen: 0, stuks: 0, laatste: null }).map((v) => v[1]),
    ];
  });
  expect(r[0][0]).toBe('3 · 120 st.');
  expect(r[0][1]).toMatch(/24/);
  expect(r[1]).toBe('1 · 5 st.');
  expect(r[2]).toEqual(['nog niet gemeld', '-']);
});

// Koude blik 4 dec 2026: de vergelijkkolom gebruikte het doeldeeg nooit.
test('vergelijkkolom kiest de schaal waarbij de meeste regels gelijk blijven', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const regel = (naam, gram) => ({ recept_id: 5, naam, gram: String(gram) });
    const scherm = (bloem, water, zout) => [
      { receptId: 5, naam: 'Bloem', gram: bloem }, { receptId: 5, naam: 'Water', gram: water }, { receptId: 5, naam: 'Zout', gram: zout },
    ];
    // De vergelijkversie stond op 25 kg; het scherm staat op 50 kg met dezelfde verhoudingen.
    const half = { aantal: 1, totaal_deeg: '25000.00', regels: [regel('Bloem', 14970.06), regel('Water', 9730.54), regel('Zout', 299.4)] };
    // De vergelijkversie stond op 50 kg; op het scherm typte de bakker er 2 kg water bij (kuip 52 kg).
    const zelfde = { aantal: 1, totaal_deeg: '50000.00', regels: [regel('Bloem', 29940.12), regel('Water', 19461.08), regel('Zout', 598.8)] };
    return [
      m.kiesSchaal(half, scherm(29940.12, 19461.08, 598.8), 1, 50000),
      m.kiesSchaal(zelfde, scherm(29940.12, 21461.08, 598.8), 1, 52000),
      // Zonder kuip op het scherm: de schaal op aantal, zoals voorheen.
      m.kiesSchaal({ aantal: 12, regels: [regel('Bloem', 6000)] }, scherm(12000, 0, 0), 24, null),
    ];
  }, VGL);
  expect(r).toEqual([2, 1, 2]);
});
