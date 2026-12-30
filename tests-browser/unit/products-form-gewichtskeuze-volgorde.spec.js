// Klikproef gewichtskeuze 10 dec 2026 (KG Busbrood A, product 1890, recept 1625), in de echte
// schermvolgorde van het productformulier: de echte modules en Alpine draaien, de server is
// nagebootst. Koppelen aan het recept laat de vraag meteen verschijnen (niet pas na een
// geweigerde opslag); b kiezen slaat niet op maar zegt wat er gekozen is; Opslaan stuurt
// gewicht_keuze "stuk" met het getypte aantal mee.

const { test, expect } = require('@playwright/test');

const INDEX = '/static/js/products-form/index.js';
const ALPINE = '/static/vendor/alpinejs-3.14.8.min.js';
const PRODUCT = { id: 1890, name: 'KG Busbrood A', vat_category: 2, weight_grams: 1000, stuks_per_batch: 90, recipe: null, recipe_name: null, prices: [], variants: [], options: [], allergens: [] };

async function open(page, server) {
  Object.assign(server, { vragen: [], opslaan: [] });
  // Playwright neemt de laatst geregistreerde route eerst: de algemene vangt de rest.
  await page.route('**/api/**', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/products/manage/1890/**', async (route) => {
    const v = route.request();
    if (v.method() === 'PATCH') {
      server.opslaan.push(JSON.parse(v.postData()));
      return route.fulfill({ json: Object.assign({}, PRODUCT, { id: 1890 }) });
    }
    return route.fulfill({ json: PRODUCT });
  });
  await page.route('**/recipes/api/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/recipes/api/recipes/1625/gewicht-keuze/') {
      server.vragen.push(url.search);
      const gewicht = url.searchParams.get('gewicht');
      const keuze = gewicht === '1000' ? { gewicht: 1000, batch_gewicht: 1181, stuks_voorstel: 106 } : null;
      return route.fulfill({ json: { gewicht_keuze: keuze } });
    }
    return route.fulfill({ json: {} });
  });
  await page.goto('/static/js/sheets/');
  await page.evaluate(async (index) => {
    window.showToast = (soort, tekst) => { (window.__toasts = window.__toasts || []).push([soort, tekst]); };
    document.body.innerHTML =
      '<script id="form-config" type="application/json">' +
      JSON.stringify({ is_new: false, product_id: 1890, categories: [], price_categories: [], vat_categories: [], allergens: [] }) +
      '</script><div id="root" x-data="productForm"></div>';
    await import(index);
  }, INDEX);
  await page.addScriptTag({ url: ALPINE });
  await expect.poll(() => staat(page, (s) => s.product && s.product.id)).toBe(1890);
}

function staat(page, fn, arg) {
  return page.evaluate(([f, a]) => {
    const s = window.Alpine.$data(document.getElementById('root'));
    // eslint-disable-next-line no-new-func
    return new Function('s', 'a', `return (${f})(s, a);`)(s, a);
  }, [fn.toString(), arg === undefined ? null : arg]);
}

test('productformulier: koppelen toont de vraag meteen, b slaat niet op, Opslaan neemt hem mee', async ({ page }) => {
  const server = {};
  await open(page, server);

  // Koppelen aan het recept: de vraag verschijnt zonder opslagpoging.
  await staat(page, (s) => s.selectRecipe({ id: 1625, name: 'KG Busbrood A', batch_invoer: true, allergens: [], allergen_labels: [] }));
  await expect.poll(() => staat(page, (s) => s.gewichtKeuzeVraag())).toContain('1181 g per stuk');
  expect(server.vragen[server.vragen.length - 1]).toBe('?product=1890&gewicht=1000&stuks=90');
  expect(server.opslaan).toEqual([]);

  // b: het product blijft 1000 g. Niets opgeslagen; het formulier zegt wat er gekozen is.
  await staat(page, (s) => s.kiesGewicht('stuk'));
  await page.waitForTimeout(400);  // de watchers en hun vertraging mogen de keuze niet wissen
  const naB = await staat(page, (s) => ({ vraag: s.gewichtKeuze(), gekozen: s.gewichtKeuzeGekozen, stuks: s.product.stuks_per_batch }));
  expect(naB.vraag).toBeNull();
  expect(naB.gekozen).toContain('1000 g');
  expect(naB.stuks).toBe(90);
  expect(server.opslaan).toEqual([]);

  // Opslaan: de keuze en het getypte aantal gaan mee; daarna is de keuze klaar.
  await staat(page, (s) => s.save());
  await expect.poll(() => server.opslaan.length).toBe(1);
  expect(server.opslaan[0]).toMatchObject({ recipe: 1625, weight_grams: 1000, stuks_per_batch: 90, gewicht_keuze: 'stuk' });
  await expect.poll(() => staat(page, (s) => s.gewichtKeuzeGekozen)).toBe('');
});

test('productformulier: a zet het batchgewicht in het formulier en de vraag verdwijnt', async ({ page }) => {
  const server = {};
  await open(page, server);
  await staat(page, (s) => s.selectRecipe({ id: 1625, name: 'KG Busbrood A', batch_invoer: true, allergens: [], allergen_labels: [] }));
  await expect.poll(() => staat(page, (s) => !!s.gewichtKeuze())).toBe(true);
  await staat(page, (s) => s.kiesGewicht('batch'));
  await page.waitForTimeout(400);
  const naA = await staat(page, (s) => ({ gewicht: s.product.weight_grams, vraag: s.gewichtKeuze(), gekozen: s.gewichtKeuzeGekozen, antwoord: s.gewichtKeuzeAntwoord }));
  expect(naA).toEqual({ gewicht: 1181, vraag: null, gekozen: expect.stringContaining('1181 g'), antwoord: '' });
  expect(server.opslaan).toEqual([]);
});
