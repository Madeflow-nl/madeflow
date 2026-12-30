// Browser-unit-test voor de productiematrix in de paginataal (BO03T012):
// static/js/production-matrix.js. NL blijft woordelijk gelijk (ook zonder catalogus);
// dag- en maandnamen volgen de paginataal.

const { test, expect } = require('@playwright/test');

const DE = {
  '%(aantal)s dag(en) konden niet geladen worden': '%(aantal)s Tag(e) konnten nicht geladen werden',
  'Einddatum moet na begindatum liggen': 'Das Enddatum muss nach dem Startdatum liegen',
  'Maximaal %(aantal)s dagen tegelijk': 'Höchstens %(aantal)s Tage gleichzeitig',
  'Ongeldige stand': 'Ungültiger Bestand',
  '%(aantal)s als derving geboekt': '%(aantal)s als Schwund verbucht',
  '%(aantal)s bijgemaakt': '%(aantal)s zusätzlich gebacken',
  'Voorraad bijgewerkt': 'Bestand aktualisiert',
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(({ taal, catalogus }) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push([soort, tekst]);
    window.__matrixData = { days: ['2026-11-17', '2026-11-18'], catProducts: { Brood: [1] } };
    window.Alpine = { data(naam, fabriek) { window.__m = fabriek(); } };
  }, { taal, catalogus });
  await page.addScriptTag({ url: '/static/js/production-matrix-qv.js' });
  await page.addScriptTag({ url: '/static/js/production-matrix.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const m = window.__m;
    const uit = { dag: [m.getDayName(0), m.mobileDayLabel()] };
    m.customStart = '2026-11-18';
    m.customEnd = '2026-11-17';
    m.applyCustom();
    uit.fout = m.dateError;
    m.customEnd = '2026-12-30';
    m.applyCustom();
    window.fetch = () => Promise.reject(new Error('uit'));
    await m.loadPeriod();
    m._getCsrfToken = () => 't';
    m.voorraadEditValue = 'x';
    await m.saveVoorraadCorrectie(1, 5);
    window.fetch = () => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({ gecorrigeerde_stand: 2, verschil: -3, richting: 'derving' }),
    });
    m.voorraadEditValue = 2;
    await m.saveVoorraadCorrectie(1, 5);
    window.fetch = () => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({ gecorrigeerde_stand: 2, verschil: 0, richting: 'gelijk' }),
    });
    m.voorraadEditValue = 2;
    await m.saveVoorraadCorrectie(1, 5);
    window.fetch = () => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({ gecorrigeerde_stand: 9, verschil: 4, richting: 'bijgemaakt' }),
    });
    m.voorraadEditValue = 9;
    await m.saveVoorraadCorrectie(1, 5);
    uit.toasts = window.__toasts.map((t) => t[1]);
    return uit;
  });
}

test('BO03T012 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.dag).toEqual(['Di', 'Dinsdag 17 nov']);
  expect(t.fout).toBe('Einddatum moet na begindatum liggen');
  expect(t.toasts).toEqual([
    'Maximaal 7 dagen tegelijk',
    '2 dag(en) konden niet geladen worden',
    'Ongeldige stand',
    '3 als derving geboekt',
    'Voorraad bijgewerkt',
    '4 bijgemaakt',
  ]);
});

test('BO03T012 DE: hele zinnen uit de catalogus, dagnamen in de paginataal', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.dag).toEqual(['Di', 'Dienstag, 17. Nov.']);
  expect(t.fout).toBe('Das Enddatum muss nach dem Startdatum liegen');
  expect(t.toasts).toEqual([
    'Höchstens 7 Tage gleichzeitig',
    '2 Tag(e) konnten nicht geladen werden',
    'Ungültiger Bestand',
    '3 als Schwund verbucht',
    'Bestand aktualisiert',
    '4 zusätzlich gebacken',
  ]);
});
