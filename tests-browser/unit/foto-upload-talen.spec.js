// Browser-unit-test voor de melding in static/js/image-upload-field.js in de paginataal (BO08T011).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt de zin uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = { 'Afbeelding kon niet worden bewerkt': 'Das Bild konnte nicht bearbeitet werden' };

async function melding(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { data: (naam, fn) => { window.__component = fn; } };
    window.imageRotate = { rotateBlob: () => Promise.reject(new Error('stuk')) };
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push(tekst);
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/image-upload-field.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(async () => {
    const c = window.__component('');
    c.$refs = { input: { files: [{ name: 'a.jpg' }] } };
    c.rotate(90);
    await new Promise((r) => setTimeout(r, 30));
    return window.__toasts;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  expect(await melding(page, 'nl', null)).toEqual(['Afbeelding kon niet worden bewerkt']);
});

test('DE krijgt de zin uit de catalogus', async ({ page }) => {
  expect(await melding(page, 'de', DE)).toEqual(['Das Bild konnte nicht bearbeitet werden']);
});
