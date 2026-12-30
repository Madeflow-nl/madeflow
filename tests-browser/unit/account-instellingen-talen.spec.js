// Browser-unit-test voor batch 29T012: de meldingen na opslaan op Instellingen volgen de
// statische taalcatalogus; zonder catalogus blijven ze woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/account-instellingen-talen.spec.js

const { test, expect } = require('@playwright/test');

async function melding(page, catalogus, ok) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
    window.__fabriek = {};
    window.Alpine = { data: (naam, fabriek) => { window.__fabriek[naam] = fabriek; } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/account-bestellingen.js' });
  return page.evaluate(async (gelukt) => {
    document.dispatchEvent(new Event('alpine:init'));
    window.fetch = () => Promise.resolve({ ok: gelukt });
    const instellingen = window.__fabriek.reminderSettings({ reminder_days: [1] });
    await instellingen.savePreferences();
    return instellingen.statusMsg;
  }, ok);
}

test('NL: meldingen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await melding(page, null, true)).toBe('Opgeslagen');
  expect(await melding(page, null, false)).toBe('Opslaan is niet gelukt, probeer het opnieuw');
});

test('met catalogus: meldingen vertaald', async ({ page }) => {
  const de = {
    'Opgeslagen': 'Gespeichert',
    'Opslaan is niet gelukt, probeer het opnieuw': 'Speichern hat nicht geklappt, bitte versuch es noch einmal',
  };
  expect(await melding(page, de, true)).toBe('Gespeichert');
  expect(await melding(page, de, false)).toBe('Speichern hat nicht geklappt, bitte versuch es noch einmal');
});
