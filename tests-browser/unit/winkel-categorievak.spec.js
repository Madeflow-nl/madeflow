// Browser-unit-test voor het categorievak van de winkelweergave
// (static/js/webshop/winkel-categorievak.js, docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

const CATS = [{ id: 1, slug: 'brood', name: 'Brood' }, { id: 2, slug: 'koffie', name: 'Koffie' }];
const PRODUCTEN = [
  { id: 10, categories: [{ id: 1 }], image: '' },
  { id: 11, categories: [{ id: 1 }], image: '/media/a.jpg' },
  { id: 12, categories: [{ id: 2 }], image: '' },
];

async function laad(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/winkel-categorievak.js' });
}

test('?categorie=<slug> kiest alleen een bekende categorie van deze winkel', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate((c) => [
    window.WinkelVak.uitUrl(c, '?categorie=koffie'),
    window.WinkelVak.uitUrl(c, '?categorie=onbekend'),
    window.WinkelVak.uitUrl(c, '?zoek=desem'),
    window.WinkelVak.uitUrl(c, ''),
  ], CATS);
  expect(uit).toEqual([2, null, null, null]);
});

test('tegel: aantal en eerste foto, zonder foto leeg', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate((p) => [
    window.WinkelVak.producten(p, { is_alles: true }).length,
    window.WinkelVak.producten(p, { id: 1 }).length,
    window.WinkelVak.foto(p, { id: 1 }),
    window.WinkelVak.foto(p, { id: 2 }),
  ], PRODUCTEN);
  expect(uit).toEqual([3, 2, '/media/a.jpg', '']);
});

test('component: kiezen zet de categorie en sluit het vak', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate((c) => {
    window.WinkelRijen = { naarBoven: () => {} };
    const w = Object.assign({ categories: c, products: [], selectedCategory: null, $refs: {} }, window.winkelWeergave());
    w.catOpen = true;
    w.kiesCategorie({ id: 2 });
    const na = [w.selectedCategory, w.catOpen, w.vakTekst()];
    w.zoekResultaat = 'desem';
    na.push(w.vakTekst(), w.tegelActief({ id: 2 }));
    return na;
  }, CATS);
  expect(uit).toEqual([2, false, 'Koffie', 'Zoekresultaten', false]);
});

test('plusje bij Eerder besteld: een boeking gaat via het venster, niet het mandje', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => {
    window.Alpine = { store: () => ({}) };
    const log = [];
    const w = Object.assign(
      { categories: [], selectedCategory: null, $refs: {}, $watch: () => {} },
      window.winkelWeergave()
    );
    w.products = [
      { id: 1, name: 'Workshop', is_boeking: true },
      { id: 2, name: 'Brood' },
      { id: 3, name: 'Koffie', variants: [{}, {}] },
    ];
    w.isBoeking = (p) => !!p.is_boeking;
    w.heeftKeuze = (p) => !!(p.variants && p.variants.length > 1);
    w.openDetailPanel = (p) => log.push('venster ' + p.name);
    w.addToCart = (p) => log.push('mandje ' + p.name);
    w.deelProducten();
    [1, 2, 3].forEach((id) => window.dispatchEvent(new CustomEvent('winkel-voeg-toe', { detail: id })));
    return log;
  });
  expect(uit).toEqual(['venster Workshop', 'mandje Brood', 'venster Koffie']);
});
