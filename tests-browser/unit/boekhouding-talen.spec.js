// Browser-unit-test voor de meldingen in static/js/settings-accounting.js (BO08T106).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  'Grootboek-koppeling opgeslagen': 'Sachkonto-Zuordnung gespeichert',
  'Niet-opgeslagen wijzigingen gaan verloren bij verversen. Doorgaan?':
    'Nicht gespeicherte Änderungen gehen beim Aktualisieren verloren. Fortfahren?',
  'Grootboeklijst vernieuwd': 'Sachkontenliste aktualisiert',
  'Vernieuwen mislukt': 'Aktualisieren fehlgeschlagen',
  '%(aantal)s rekening(en) opgehaald': '%(aantal)s Konto/Konten abgerufen',
  'Ophalen mislukt': 'Abrufen fehlgeschlagen',
};

// Laadt het script met een nagemaakte Alpine; showToast legt alles vast en stopt na de eerste
// melding, zodat de volgende stap (pagina herladen) niet bereikt wordt.
async function laad(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    const veld = document.createElement('input');
    veld.name = 'csrfmiddlewaretoken';
    veld.value = 'x';
    document.body.appendChild(veld);
    window.__c = {};
    window.Alpine = { data: (naam, fn) => { window.__c[naam] = fn; } };
    window.__toasts = [];
    let n = 0;
    window.showToast = (soort, tekst) => {
      window.__toasts.push([soort, tekst]);
      if (n++ === 0) { throw new Error('stop'); }
    };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings-accounting.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function melding(page, naam, actie, antwoord) {
  return page.evaluate(async ([naam, actie, antwoord]) => {
    const c = window.__c[naam]();
    c.$root = { querySelectorAll: () => [], dataset: { saveUrl: '/x', refreshUrl: '/y' } };
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve(antwoord) });
    c[actie]();
    await new Promise((klaar) => setTimeout(klaar, 100));
    return window.__toasts.map((t) => t[1]);
  }, [naam, actie, antwoord]);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await laad(page, 'nl', null);
  const t = await melding(page, 'ledgerMappingCard', 'save', { success: true });
  expect(t[0]).toBe('Grootboek-koppeling opgeslagen');
});

test('DE: opslaan, verversen en tellen gebruiken de catalogus', async ({ page }) => {
  await laad(page, 'de', DE);
  expect((await melding(page, 'ledgerMappingCard', 'save', { success: true }))[0]).toBe('Sachkonto-Zuordnung gespeichert');
  await laad(page, 'de', DE);
  expect((await melding(page, 'ledgerMappingCard', 'refresh', { success: true }))[0]).toBe('Sachkontenliste aktualisiert');
  await laad(page, 'de', DE);
  expect((await melding(page, 'ledgerMappingCard', 'refresh', { success: false }))[0]).toBe('Aktualisieren fehlgeschlagen');
  await laad(page, 'de', DE);
  expect((await melding(page, 'bitcoinAccountCard', 'refresh', { success: true, count: 3 }))[0]).toBe('3 Konto/Konten abgerufen');
  await laad(page, 'de', DE);
  expect((await melding(page, 'bitcoinAccountCard', 'refresh', { success: false }))[0]).toBe('Abrufen fehlgeschlagen');
});

test('DE: de vraag bij niet-opgeslagen wijzigingen komt uit de catalogus', async ({ page }) => {
  await laad(page, 'de', DE);
  let vraag = '';
  page.on('dialog', async (dialog) => { vraag = dialog.message(); await dialog.dismiss(); });
  await page.evaluate(() => {
    const c = window.__c.ledgerMappingCard();
    c.$root = { querySelectorAll: () => [], dataset: {} };
    c.dirty = true;
    c.refresh();
  });
  expect(vraag).toBe('Nicht gespeicherte Änderungen gehen beim Aktualisieren verloren. Fortfahren?');
});
