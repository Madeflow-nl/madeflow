// Browser-unit-test voor static/js/customer-tijdlijn.js in de paginataal (BO06T032). NL blijft
// woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.
// Alpine, fetch en showConfirm zijn stubs.

const { test, expect } = require('@playwright/test');

const DE = {
  'De tijdlijn kon niet worden geladen. Ververs de pagina en probeer het opnieuw.': 'Der Zeitverlauf konnte nicht geladen werden. Lade die Seite neu und versuche es noch einmal.',
  'deze beoordeling': 'diese Bewertung',
  'Weet je zeker dat je "%(naam)s" wilt verwijderen? Dit kan niet terug.': 'Bist du sicher, dass du „%(naam)s“ löschen möchtest? Das kann nicht rückgängig gemacht werden.',
  'Beoordeling verwijderen': 'Bewertung löschen',
  'Verwijderen': 'Löschen',
  'De beoordeling kon niet worden verwijderd.': 'Die Bewertung konnte nicht gelöscht werden.',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    window.__bevestig = [];
    window.__alerts = [];
    window.showConfirm = (o) => { window.__bevestig.push([o.title, o.desc, o.confirmText]); };
    window.alert = (tekst) => { window.__alerts.push(tekst); };
    window.Alpine = { data: (naam, fn) => { window.__tijdlijn = fn; } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/customer-tijdlijn.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function gedrag(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    const t = window.__tijdlijn('/tijdlijn/', '/verwijder/');
    t.vraagEnVerwijder({ dataset: { beoordelingVerwijderen: '7', beoordelingNaam: 'Beoordeling: 3 sterren, Desembrood' } });
    t.vraagEnVerwijder({ dataset: { beoordelingVerwijderen: '8' } });
    window.fetch = () => Promise.resolve({ ok: false, status: 500, json: () => Promise.resolve({}) });
    t.verwijder('7');
    await wacht();
    const lijst = document.createElement('div');
    t.$refs = { filter: document.createElement('form'), lijst };
    t.laad(1);
    await wacht();
    return { bevestig: window.__bevestig, alerts: window.__alerts, laadfout: lijst.textContent };
  });
}

test('BO06T032 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const u = await gedrag(page);
  expect(u.bevestig).toEqual([
    ['Beoordeling verwijderen', 'Weet je zeker dat je "Beoordeling: 3 sterren, Desembrood" wilt verwijderen? Dit kan niet terug.', 'Verwijderen'],
    ['Beoordeling verwijderen', 'Weet je zeker dat je "deze beoordeling" wilt verwijderen? Dit kan niet terug.', 'Verwijderen'],
  ]);
  expect(u.alerts).toEqual(['De beoordeling kon niet worden verwijderd.']);
  expect(u.laadfout).toBe('De tijdlijn kon niet worden geladen. Ververs de pagina en probeer het opnieuw.');
});

test('BO06T032 DE: bevestiging en foutmeldingen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const u = await gedrag(page);
  expect(u.bevestig).toEqual([
    ['Bewertung löschen', 'Bist du sicher, dass du „Beoordeling: 3 sterren, Desembrood“ löschen möchtest? Das kann nicht rückgängig gemacht werden.', 'Löschen'],
    ['Bewertung löschen', 'Bist du sicher, dass du „diese Bewertung“ löschen möchtest? Das kann nicht rückgängig gemacht werden.', 'Löschen'],
  ]);
  expect(u.alerts).toEqual(['Die Bewertung konnte nicht gelöscht werden.']);
  expect(u.laadfout).toBe('Der Zeitverlauf konnte nicht geladen werden. Lade die Seite neu und versuche es noch einmal.');
});
