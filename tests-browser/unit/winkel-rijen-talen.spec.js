// Browser-unit-test voor de winkelweergave rijen in de paginataal (batches 46T011 en verder):
// static/js/webshop/winkel-zoekbalk.js, winkel-rijen.js en winkel-categorievak.js.
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere paginataal krijgt hele
// zinnen uit de catalogus. De zoekterm komt er één keer in, ook als hij zelf iets als
// %(aantal)s bevat.

const { test, expect } = require('@playwright/test');

const FR_MEERVOUD = {
  'Toon het resultaat voor “%(zoekterm)s”': [
    'Voir le résultat pour «\u00a0%(zoekterm)s\u00a0»',
    'Voir les %(aantal)s résultats pour «\u00a0%(zoekterm)s\u00a0»',
  ],
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = {
        gettext: (s) => (catalogus.__tekst && catalogus.__tekst[s]) || s,
        ngettext: (een, meer, n) => {
          const eigen = catalogus[een];
          if (eigen) return n > 1 ? eigen[1] : eigen[0];
          return n === 1 ? een : meer;
        },
      };
    }
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/webshop/winkel-zoekbalk.js' });
  await page.addScriptTag({ url: '/static/js/webshop/winkel-rijen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/winkel-zoeker.js' });
  await page.addScriptTag({ url: '/static/js/webshop/winkel-categorievak.js' });
}

function vak(page) {
  return page.evaluate(() => {
    const w = Object.assign({ categories: [{ id: 2, name: 'Brood' }], selectedCategory: null }, window.winkelWeergave());
    const uit = [w.huidigeCategorie(), w.vakTekst()];
    w.zoekResultaat = 'desem';
    uit.push(w.vakTekst());
    w.zoekResultaat = '';
    w.selectedCategory = 2;
    uit.push(w.vakTekst());
    return uit;
  });
}

function rijen(page) {
  return page.evaluate(() => {
    const r = window.WinkelRijen;
    return {
      aantal: [0, 1, 2].map(r.aantal),
      vijf: r.bekijkAlle(5, 'Brood %(aantal)s'),
      een: r.bekijkAlle(1, 'Brood'),
    };
  });
}

function toonAlles(page) {
  return page.evaluate(() => [
    window.WinkelZoekbalk.toonAllesTekst(1, 'desem'),
    window.WinkelZoekbalk.toonAllesTekst(2, 'desem'),
    window.WinkelZoekbalk.toonAllesTekst(3, '%(aantal)s'),
  ]);
}

test('46T011 NL zonder catalogus: knop onder de suggesties woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await toonAlles(page)).toEqual([
    'Toon het resultaat voor “desem”',
    'Toon alle 2 resultaten voor “desem”',
    'Toon alle 3 resultaten voor “%(aantal)s”',
  ]);
});

test('46T011 FR: hele zin met meervoud uit de catalogus, zoekterm letterlijk', async ({ page }) => {
  await boot(page, FR_MEERVOUD);
  expect(await toonAlles(page)).toEqual([
    'Voir le résultat pour «\u00a0desem\u00a0»',
    'Voir les 2 résultats pour «\u00a0desem\u00a0»',
    'Voir les 3 résultats pour «\u00a0%(aantal)s\u00a0»',
  ]);
});

const FR_RIJEN = {
  '%(aantal)s product': ['%(aantal)s produit', '%(aantal)s produits'],
  'Bekijk %(aantal)s product': ['Voir %(aantal)s produit', 'Voir les %(aantal)s produits'],
  'Bekijk %(aantal)s product in %(categorie)s': [
    'Voir %(aantal)s produit dans %(categorie)s',
    'Voir les %(aantal)s produits dans %(categorie)s',
  ],
  'Bekijk %(aantal)s': ['Voir les %(aantal)s', 'Voir les %(aantal)s'],
};

test('46T012 NL zonder catalogus: aantallen en bekijk-knoppen woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await rijen(page)).toEqual({
    aantal: ['0 producten', '1 product', '2 producten'],
    vijf: {
      kort: 'Bekijk alle 5 producten',
      lang: 'Bekijk alle 5 producten in Brood %(aantal)s',
      eind: 'Bekijk alle 5',
    },
    een: { kort: 'Bekijk 1 product', lang: 'Bekijk 1 product in Brood', eind: 'Bekijk 1' },
  });
});

test('46T012 FR: hele zinnen, meervoud volgens het Frans (0 en 1 enkelvoud)', async ({ page }) => {
  await boot(page, FR_RIJEN);
  const uit = await rijen(page);
  expect(uit.aantal).toEqual(['0 produit', '1 produit', '2 produits']);
  expect(uit.vijf).toEqual({
    kort: 'Voir les 5 produits',
    lang: 'Voir les 5 produits dans Brood %(aantal)s',
    eind: 'Voir les 5',
  });
});

test('46T013 NL zonder catalogus: categorievak woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await vak(page)).toEqual(['Alle producten', 'Alle producten', 'Zoekresultaten', 'Brood']);
});

test('46T013 FR: vaste teksten uit de catalogus, categorienaam letterlijk', async ({ page }) => {
  await boot(page, { __tekst: { 'Alle producten': 'Tous les produits', 'Zoekresultaten': 'Résultats de recherche' } });
  expect(await vak(page)).toEqual(['Tous les produits', 'Tous les produits', 'Résultats de recherche', 'Brood']);
});
