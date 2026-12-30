// Browser-unit-test: het venster "In gebruik nemen" noemt allergenen bij naam, niet als code
// (static/js/sheets/recipe-detail/versie-datum.js::datumGevolgen, filmopname 7 dec 2026: "nuts").

const { test, expect } = require('@playwright/test');

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('allergenen erbij en eraf staan met hun naam in de schermtaal', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { versieDatumMixin } = await import('/static/js/sheets/recipe-detail/versie-datum.js');
    const zelf = Object.assign({}, versieDatumMixin, {
      allergeenNamen: { nuts: 'Noten', milk: 'Melk' },
      datumVenster: { gevolgen: { allergenen_erbij: ['nuts'], allergenen_eraf: ['milk', 'onbekend'] } },
    });
    return zelf.datumGevolgen().map((g) => g.tekst);
  });
  expect(r).toEqual(['Allergenen erbij: Noten', 'Allergenen eraf: Melk, onbekend']);
});

test('de batch verandert: één zin met de batch, geen stuksgewicht (R16g/R16h)', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { versieDatumMixin } = await import('/static/js/sheets/recipe-detail/versie-datum.js');
    const met = (gevolgen) => Object.assign({}, versieDatumMixin, { datumVenster: { gevolgen } })
      .datumGevolgen().map((g) => g.tekst);
    return [
      met({ batch: { oud: '6500.00', nieuw: '7000.00' } }),
      met({ batch: { oud: '6500.00', nieuw: '6500.00' } }),
      met({ batch: { oud: null, nieuw: '6500.00' } }),
      met({ stuksgewicht: { oud: '650.00', nieuw: '700.00' } }),
    ];
  });
  expect(r).toEqual([['Batch 6,500 kg → 7,000 kg'], [], [], []]);
});

// Bakkersproef 9 dec 2026: de basis kreeg notenmix; het venster noemde de variant niet.
test('recepten die dit recept gebruiken staan erbij met hun nieuwe allergenen', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { versieDatumMixin } = await import('/static/js/sheets/recipe-detail/versie-datum.js');
    const zelf = Object.assign({}, versieDatumMixin, {
      allergeenNamen: { nuts: 'Noten' },
      datumVenster: { gevolgen: { allergenen_erbij: ['nuts'], gebruikers: [{ naam: 'Rozijnenbrood', allergenen_erbij: ['nuts'] }] } },
    });
    return zelf.datumGevolgen().map((g) => [g.tekst, g.waarschuwing]);
  });
  expect(r).toEqual([['Allergenen erbij: Noten', true], ['Ook in Rozijnenbrood: Noten erbij', true]]);
});

// Hertest bakkersproef 9 dec 2026: v3 per 12 dec zette een geplande v2 (11 dec) stil terug naar proef.
test('een eerder geplande versie die terug naar proef gaat, staat in het venster', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { versieDatumMixin } = await import('/static/js/sheets/recipe-detail/versie-datum.js');
    document.documentElement.lang = 'nl';
    const zelf = Object.assign({}, versieDatumMixin, {
      datumVenster: { gevolgen: { terug_naar_proef: [{ nummer: 2, naam: 'meer water', ingangsdatum: '2026-12-11' }] } },
    });
    return zelf.datumGevolgen().map((g) => [g.tekst, g.waarschuwing]);
  });
  expect(r).toEqual([['v2, gepland vanaf 11 dec, gaat terug naar proef.', true]]);
});

// Klikproef 11 dec 2026, punt 7: "Vanaf vandaag bak je v3" terwijl de lijst v4, v2, v1 toont;
// de proef staat in de lijst met zijn naam, dus het venster noemt die naam.
test('een proef in gebruik nemen noemt de proef bij naam, niet een nummer uit het niets', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const { versieDatumMixin } = await import('/static/js/sheets/recipe-detail/versie-datum.js');
    document.documentElement.lang = 'nl';
    const venster = (proef, datum) => Object.assign({}, versieDatumMixin, {
      datumVenster: { proef, huidigNummer: 4, datum, gevolgen: {} },
    }).datumZin();
    const proef = { id: 9, status: 'proef', nummer: 3, naam: 'KG keuze b' };
    const eerder = { id: 2, status: 'eerder', nummer: 2, naam: 'KG 100 stuks' };
    return [venster(proef, ''), venster(proef, '2026-12-14'), venster(eerder, '')];
  });
  expect(r).toEqual([
    'Vanaf vandaag bak je proef “KG keuze b”; die heet dan v3.',
    'Tot en met 13 dec bak je nog v4; vanaf 14 dec proef “KG keuze b”, die dan v3 heet.',
    'Vanaf vandaag bak je v2.',
  ]);
});
