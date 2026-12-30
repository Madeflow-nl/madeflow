// Browser-unit-test voor batch 61T001: ritmezin, datum en meldingen van recurring.js volgen de
// paginataal; zonder catalogus (backoffice) blijft alles woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recurring-taal.spec.js

const { test, expect } = require('@playwright/test');

async function zinnen(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([t, c]) => {
    document.documentElement.setAttribute('lang', t);
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/recurring.js' });
  return page.evaluate(async () => {
    const antwoord = (status, tekst) => ({ status, text: () => Promise.resolve(tekst) });
    const uit = [];
    const r = window.recurringCreate(1, 2, '', '');
    r.startDate = '2026-11-20';
    uit.push(r.ritmeZin);
    r.frequency = 'custom_interval';
    r.intervalDays = 10;
    r.startDate = '';
    uit.push(r.ritmeZin);
    uit.push(await window.recurringFormatError(antwoord(502, '<html>')));
    uit.push(await window.recurringFormatError(antwoord(400, '{}')));
    const lijst = window.recurringList();
    lijst.pauseModal.until = '';
    lijst.submitPause();
    uit.push(lijst.pauseModal.error);
    return uit;
  });
}

test('NL: zinnen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await zinnen(page, 'nl', null)).toEqual([
    'Elke week, voor het eerst op vrijdag 20 november 2026.',
    'Om de 10 dagen.',
    'Server-fout (status 502).',
    'Onbekende fout (status 400).',
    'Kies een datum.',
  ]);
});

test('met catalogus: hele zinnen en datum in de paginataal', async ({ page }) => {
  const de = {
    'Elke week': 'Jede Woche',
    '%(ritme)s, voor het eerst op %(datum)s.': '%(ritme)s, zum ersten Mal am %(datum)s.',
    'Om de %(aantal)s dagen': 'Alle %(aantal)s Tage',
    'Server-fout (status %(status)s).': 'Serverfehler (Status %(status)s).',
    'Onbekende fout (status %(status)s).': 'Unbekannter Fehler (Status %(status)s).',
    'Kies een datum.': 'Wähle ein Datum.',
  };
  expect(await zinnen(page, 'de', de)).toEqual([
    'Jede Woche, zum ersten Mal am Freitag, 20. November 2026.',
    'Alle 10 Tage.',
    'Serverfehler (Status 502).',
    'Unbekannter Fehler (Status 400).',
    'Wähle ein Datum.',
  ]);
});
