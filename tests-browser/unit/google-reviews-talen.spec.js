// Browser-unit-test voor static/js/settings-google-reviews.js in de paginataal (BO08T008).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Het place-ID is een technische waarde en blijft staan.

const { test, expect } = require('@playwright/test');

const DE = {
  'Google Place ID: %(id)s': 'Google Place ID: %(id)s',
  'Klik op Opslaan om reviews op je webshop te tonen': 'Klicke auf Speichern, um Rezensionen in deinem Onlineshop anzuzeigen',
  'Er ging iets mis.': 'Etwas ist schiefgelaufen.',
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { data: (naam, fn) => { window.__component = fn; } };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings-google-reviews.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const maak = (dataset) => {
      const c = window.__component();
      c.$el = { dataset };
      c.$nextTick = (f) => f();
      return c;
    };
    const uit = {};
    const gekoppeld = maak({ placeId: 'ChIJ123' });
    gekoppeld.init();
    uit.naam = gekoppeld.linkedName;
    uit.adres = gekoppeld.linkedAddress;
    const zoek = maak({ placeId: '' });
    zoek.searchUrl = '/zoek/';
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve({ error: true }) });
    zoek._fetchPlaces('brood', () => {});
    await new Promise((r) => setTimeout(r, 20));
    uit.fout = zoek.searchError;
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve({ error: true, message: 'Van de server' }) });
    zoek._fetchPlaces('brood', () => {});
    await new Promise((r) => setTimeout(r, 20));
    uit.servermelding = zoek.searchError;
    return uit;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.naam).toBe('Google Place ID: ChIJ123');
  expect(t.adres).toBe('Klik op Opslaan om reviews op je webshop te tonen');
  expect(t.fout).toBe('Er ging iets mis.');
  expect(t.servermelding).toBe('Van de server');
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.naam).toBe('Google Place ID: ChIJ123');
  expect(t.adres).toBe('Klicke auf Speichern, um Rezensionen in deinem Onlineshop anzuzeigen');
  expect(t.fout).toBe('Etwas ist schiefgelaufen.');
  expect(t.servermelding).toBe('Van de server');
});
