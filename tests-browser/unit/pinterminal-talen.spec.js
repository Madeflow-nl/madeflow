// Browser-unit-test voor de meldingen in static/js/settings/pinterminal.js (BO08T112).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  'Zoeken mislukt': 'Suche fehlgeschlagen',
  'Geen terminals gevonden op je Mollie-account.': 'Keine Terminals in deinem Mollie-Konto gefunden.',
  'Terminal gekoppeld': 'Terminal verknüpft',
  'Koppelen mislukt': 'Verknüpfen fehlgeschlagen',
  'Weet je zeker dat je deze terminal wilt ontkoppelen?': 'Möchtest du dieses Terminal wirklich entkoppeln?',
  'Terminal ontkoppeld': 'Terminal entkoppelt',
  'Ontkoppelen mislukt': 'Entkoppeln fehlgeschlagen',
};

async function laad(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__c = {};
    window.Alpine = { data: (naam, fn) => { window.__c[naam] = fn; } };
    window.__toasts = [];
    window.showToast = (soort, tekst) => { window.__toasts.push([soort, tekst]); };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/settings/pinterminal.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function meldingen(page, actie, antwoord, ok = true) {
  return page.evaluate(async ([actie, antwoord, ok]) => {
    const c = window.__c.pinterminalCard();
    c.$root = { dataset: { discoverUrl: '/x', koppelUrl: '/y' } };
    c.locations = [{ id: 1, name: 'Winkel' }];
    window.fetch = () => Promise.resolve({ ok, json: () => Promise.resolve(antwoord) });
    if (actie === 'zoek') c.zoek();
    if (actie === 'koppel') c.koppel({ terminal_id: 't1', locationId: 1 });
    if (actie === 'ontkoppel') {
      window.confirm = () => true;
      c.ontkoppel({ currentTarget: { dataset: { url: '/z' }, closest: () => null } });
    }
    await new Promise((klaar) => setTimeout(klaar, 100));
    return window.__toasts.map((t) => t[1]);
  }, [actie, antwoord, ok]);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await laad(page, 'nl', null);
  expect(await meldingen(page, 'zoek', { terminals: [] })).toEqual(['Geen terminals gevonden op je Mollie-account.']);
  await laad(page, 'nl', null);
  expect(await meldingen(page, 'koppel', {})).toEqual(['Terminal gekoppeld']);
});

test('DE: zoeken, koppelen en ontkoppelen gebruiken de catalogus', async ({ page }) => {
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'zoek', { terminals: [] })).toEqual(['Keine Terminals in deinem Mollie-Konto gefunden.']);
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'zoek', {}, false)).toEqual(['Suche fehlgeschlagen']);
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'koppel', {})).toEqual(['Terminal verknüpft']);
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'koppel', {}, false)).toEqual(['Verknüpfen fehlgeschlagen']);
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'ontkoppel', {})).toEqual(['Terminal entkoppelt']);
  await laad(page, 'de', DE);
  expect(await meldingen(page, 'ontkoppel', {}, false)).toEqual(['Entkoppeln fehlgeschlagen']);
});

test('DE: de bevestigingsvraag komt uit de catalogus', async ({ page }) => {
  await laad(page, 'de', DE);
  let vraag = '';
  await page.evaluate(() => {
    window.confirm = (t) => { window.__vraag = t; return false; };
  });
  await page.evaluate(() => {
    const c = window.__c.pinterminalCard();
    c.ontkoppel({ currentTarget: { dataset: { url: '/z' }, closest: () => null } });
  });
  vraag = await page.evaluate(() => window.__vraag);
  expect(vraag).toBe('Möchtest du dieses Terminal wirklich entkoppeln?');
});
