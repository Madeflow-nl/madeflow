// Browser-unit-test voor batch 51T011: de meldingen van de wijzigpagina (order_edit.js) volgen de
// statische taalcatalogus; zonder catalogus blijven ze woordelijk NL.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/order-edit-meldingen.spec.js

const { test, expect } = require('@playwright/test');

async function meldingen(page, catalogus) {
  await page.goto('/');
  await page.evaluate((c) => {
    if (c) window.django = { gettext: (s) => c[s] || s };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/_add_product_mixin.js' });
  await page.addScriptTag({ url: '/static/js/webshop/order_edit.js' });
  return page.evaluate(async () => {
    const antwoord = (status, tekst) => ({ ok: false, status, text: () => Promise.resolve(tekst) });
    const uit = [];
    uit.push(await window._oeFormatError(antwoord(502, '<html>kapot</html>')));
    uit.push(await window._oeFormatError(antwoord(400, '{}')));
    uit.push(await window._oeFormatError(antwoord(400, '{"pickup_date": ["Te laat."]}')));
    window.setTimeout = () => 0;
    const oe = window.orderEdit(1, '2026-11-20', 1, [], '');
    oe.selectedLocationId = 2;
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    oe.saveLocation();
    await new Promise((r) => Promise.resolve().then(() => Promise.resolve()).then(() => Promise.resolve()).then(r));
    uit.push(oe.toast);
    oe.selectedLocationId = 3;
    oe.currentLocationId = 1;
    window.fetch = () => Promise.reject(new Error(''));
    oe.saveLocation();
    await new Promise((r) => Promise.resolve().then(() => Promise.resolve()).then(r));
    uit.push(oe.locError);
    return uit;
  });
}

test('NL: meldingen ongewijzigd zonder catalogus', async ({ page }) => {
  expect(await meldingen(page, null)).toEqual([
    'Server-fout (status 502).', 'Onbekende fout (status 400).', 'Te laat.',
    'Locatie gewijzigd', 'Opslaan mislukt.',
  ]);
});

test('met catalogus: meldingen vertaald als hele zin', async ({ page }) => {
  const fr = {
    'Server-fout (status %(status)s).': 'Erreur du serveur (statut %(status)s).',
    'Onbekende fout (status %(status)s).': 'Erreur inconnue (statut %(status)s).',
    'Locatie gewijzigd': 'Point de retrait modifié',
    'Opslaan mislukt.': 'L’enregistrement a échoué.',
  };
  expect(await meldingen(page, fr)).toEqual([
    'Erreur du serveur (statut 502).', 'Erreur inconnue (statut 400).', 'Te laat.',
    'Point de retrait modifié', 'L’enregistrement a échoué.',
  ]);
});
