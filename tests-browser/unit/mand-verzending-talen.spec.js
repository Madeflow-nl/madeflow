// Browser-unit-test voor batch 49T002: de verzendregel in de mand bij post in de paginataal
// (static/js/webshop/mand-verzending.js). Hele zinnen per verpakking met het bedrag als
// benoemde placeholder; NL blijft woordelijk gelijk, ook zonder catalogus.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mand-verzending-talen.spec.js

const { test, expect } = require('@playwright/test');

const FR = {
  'Gratis download, per mail': 'Téléchargement gratuit, par e-mail',
  'Per post als brievenbuspakje: %(bedrag)s': 'Envoi en petit colis\u00a0: %(bedrag)s',
  'Per post als pakket: gratis': 'Envoi en colis\u00a0: gratuit',
  'Pakket %(bedrag)s': 'Colis %(bedrag)s',
  'Brievenbuspakje %(bedrag)s': 'Petit colis %(bedrag)s',
  'nog %(bedrag)s tot gratis': 'encore %(bedrag)s avant la livraison gratuite',
  'ophalen is gratis': 'le retrait est gratuit',
  'Je krijgt gratis verzending': 'La livraison est offerte',
};

const BRIEF = { soort: 'brievenbuspakje', prijs: '3.95', gratis: false, nog_tot_gratis: '53.50' };
const PAKKET = { soort: 'pakket', prijs: '7.95', gratis: false, nog_tot_gratis: null };

async function lees(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/webshop/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mand-verzending.js' });
  const uit = await page.evaluate(([b, p]) => {
    const m = window.MandVerzending;
    return [
      m.zinVoor({ digitaal: true }),
      m.zinVoor(b),
      m.zinVoor(Object.assign({}, p, { gratis: true })),
      m.kortVoor(p, true),
      m.kortVoor(b, true),
      m.kortVoor(Object.assign({}, b, { gratis: true }), true),
    ];
  }, [BRIEF, PAKKET]);
  return uit.map((t) => t.replace(/ /g, ' '));
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  expect(await lees(page, 'nl', null)).toEqual([
    'Gratis download, per mail',
    'Per post als brievenbuspakje: € 3,95',
    'Per post als pakket: gratis',
    'Pakket € 7,95 · ophalen is gratis',
    'Brievenbuspakje € 3,95 · nog € 53,50 tot gratis',
    'Je krijgt gratis verzending',
  ]);
});

test('Frans: hele zinnen met het bedrag in de notatie van de paginataal', async ({ page }) => {
  expect(await lees(page, 'fr', FR)).toEqual([
    'Téléchargement gratuit, par e-mail',
    'Envoi en petit colis : 3,95 €',
    'Envoi en colis : gratuit',
    'Colis 7,95 € · le retrait est gratuit',
    'Petit colis 3,95 € · encore 53,50 € avant la livraison gratuite',
    'La livraison est offerte',
  ]);
});
