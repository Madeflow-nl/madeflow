// Besluit productowner 9 dec 2026 (1a, 5a vervalt): een product zonder gewicht krijgt bij koppelen aan
// een recept per stuk geen afgeleid gewicht meer. Het receptblok vraagt dan het gewicht van het
// product (het aantal stuks volgt uit dat gewicht); de server weigert zonder (weight_grams).
//
// Draait lokaal via playwright.unit.config.js: de echte state.js en recipe.js.

const { test, expect } = require('@playwright/test');

async function koppel(page, { gewicht, perBatch, varianten }) {
  await page.goto('/');
  return page.evaluate(async (a) => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const component = Object.assign(
      state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin
    );
    component.product.weight_grams = a.gewicht;
    component.variants = a.varianten || [];
    window.fetch = function () { return new Promise(function () {}); };
    const voor = component.gewichtBijKoppelenTonen();
    component.selectRecipe({
      id: 25, name: 'Bolletjesdeeg', ingredients_text: '', allergens: [], allergen_labels: [],
      batch_invoer: a.perBatch,
    });
    const na = component.gewichtBijKoppelenTonen();
    component.product.weight_grams = 75;
    const getypt = component.gewichtBijKoppelenTonen();
    component.unlinkRecipe();
    return { voor, na, getypt, los: component.gewichtBijKoppelenTonen() };
  }, { gewicht, perBatch, varianten });
}

test('recept per stuk, product zonder gewicht: het blok vraagt het gewicht en blijft staan bij typen', async ({ page }) => {
  const uit = await koppel(page, { gewicht: null, perBatch: false });
  expect(uit).toEqual({ voor: false, na: true, getypt: true, los: false });
});

test('product met gewicht: geen vraag, gedraagt zich als nu', async ({ page }) => {
  const uit = await koppel(page, { gewicht: 60, perBatch: false });
  expect(uit.na).toBe(false);
});

test('recept per batch of product met varianten: geen vraag', async ({ page }) => {
  expect((await koppel(page, { gewicht: null, perBatch: true })).na).toBe(false);
  expect((await koppel(page, { gewicht: null, perBatch: false, varianten: [{ id: 1 }] })).na).toBe(false);
});

// Besluit productowner 9 dec 2026 ("1a", klikproef: klik9-koek werd stil 1 stuk van 1905 g): een product
// zonder gewicht aan een recept per batch vraagt hoeveel stuks er uit één batch komen; het gewicht
// volgt daaruit. Niet het gewicht vragen.
async function koppelBatch(page, { gewicht, varianten }) {
  await page.goto('/');
  return page.evaluate(async (a) => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const component = Object.assign(
      state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin
    );
    component.product.weight_grams = a.gewicht;
    component.variants = a.varianten || [];
    window.fetch = function () { return new Promise(function () {}); };
    component.selectRecipe({
      id: 31, name: 'klik9-batch', ingredients_text: '', allergens: [], allergen_labels: [], batch_invoer: true,
    });
    const na = [component.stuksBijKoppelenTonen(), component.gewichtBijKoppelenTonen()];
    component.product.stuks_per_batch = '12';
    const getypt = component.stuksBijKoppelenTonen();
    component.unlinkRecipe();
    return { na, getypt, los: component.stuksBijKoppelenTonen() };
  }, { gewicht, varianten });
}

test('recept per batch, product zonder gewicht: het blok vraagt de stuks uit één batch, niet het gewicht', async ({ page }) => {
  expect(await koppelBatch(page, { gewicht: null })).toEqual({ na: [true, false], getypt: true, los: false });
});

test('recept per batch, product met gewicht of varianten: geen stuksvraag', async ({ page }) => {
  expect((await koppelBatch(page, { gewicht: 80 })).na).toEqual([false, false]);
  expect((await koppelBatch(page, { gewicht: null, varianten: [{ id: 1 }] })).na).toEqual([false, false]);
});

// De productowner 10 dec 2026 ("1a dan is het namelijk een keuze"): passen gewicht en batch niet bij elkaar,
// dan kiest de bakker; er verandert niets stil. Klikproef 10 dec: kiezen vult het formulier
// (Opslaan bewaart), b houdt het getypte aantal, en een nieuwe verandering vraagt opnieuw.
test('gewichtskeuze: vraag, twee antwoorden, niets meteen opgeslagen', async ({ page }) => {
  await page.goto('/');
  const uit = await page.evaluate(async () => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const maak = () => {
      const c = Object.assign(state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin);
      c.product.name = 'Brood';
      c.product.recipe = 25;
      c.product.weight_grams = 1000;
      c.product.stuks_per_batch = '90';
      c.errors = { gewicht_keuze: { gewicht: '1000', batch_gewicht: '1063', stuks_voorstel: '106' } };
      c.opgeslagen = 0;
      c.save = function () { c.opgeslagen += 1; };
      return c;
    };
    const a = maak();
    const tekst = [a.gewichtKeuzeVraag(), a.gewichtKeuzeBatch(), a.gewichtKeuzeStuk()];
    a.kiesGewicht('batch');
    // De watcher na het zetten van het gewicht: de keuze zelf wist de keuze niet.
    a.gewichtKeuzeVeranderd();
    const b = maak();
    b.kiesGewicht('stuk');
    const bVoor = { antwoord: b.gewichtKeuzeAntwoord, stuks: b.product.stuks_per_batch, vraag: b.gewichtKeuze() };
    // Daarna andere stuks: de keuze vervalt, de vraag komt terug.
    window.fetch = function () { return new Promise(function () {}); };
    b.product.stuks_per_batch = '80';
    b.gewichtKeuzeVeranderd();
    const geen = maak();
    geen.errors = {};
    return {
      tekst,
      a: { gewicht: a.product.weight_grams, opgeslagen: a.opgeslagen, gekozen: a.gewichtKeuzeGekozen, antwoord: a.gewichtKeuzeAntwoord, vraag: a.gewichtKeuze(), fout: 'gewicht_keuze' in a.errors },
      b: { ...bVoor, opgeslagen: b.opgeslagen, gekozen: b.gewichtKeuzeGekozen },
      geen: geen.gewichtKeuze(),
    };
  });
  expect(uit.tekst[0]).toContain('1063');
  expect(uit.tekst[1]).toContain('1063');
  expect(uit.tekst[2]).toContain('106 stuks');
  expect(uit.a).toEqual({
    gewicht: 1063, opgeslagen: 0, gekozen: expect.stringContaining('1063 g'), antwoord: '', vraag: null, fout: false,
  });
  expect(uit.b.antwoord).toBe('stuk');
  expect(uit.b.stuks).toBe('90');  // het getypte aantal blijft staan (was: stil leeg, dan 99)
  expect(uit.b.vraag).toBeNull();
  expect(uit.b.opgeslagen).toBe(0);
  expect(uit.b.gekozen).toBe('');  // na 80 stuks geldt de keuze niet meer
  expect(uit.geen).toBeNull();
});

test('gewichtskeuze verschijnt zodra het verschil ontstaat, niet pas na opslaan', async ({ page }) => {
  await page.goto('/');
  const uit = await page.evaluate(async () => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const c = Object.assign(state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin);
    c.product.name = 'KG Busbrood';
    c.product.id = 1890;
    c.isNew = false;
    c.product.weight_grams = 1000;
    const urls = [];
    window.fetch = function (url) {
      urls.push(url);
      const keuze = url.indexOf('gewicht=1000') >= 0
        ? { gewicht: 1000, batch_gewicht: 1063, stuks_voorstel: 106 } : null;
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ gewicht_keuze: keuze }) });
    };
    const zonder = await c.vraagGewichtKeuze();  // nog geen recept: niets te vragen
    c.product.recipe = 1625;
    await c.vraagGewichtKeuze();
    const vraag = c.gewichtKeuzeVraag();
    c.product.weight_grams = 1063;
    await c.vraagGewichtKeuze();
    return { zonder, vraag, url: urls[0], na: c.gewichtKeuze() };
  });
  expect(uit.zonder).toBeNull();
  expect(uit.vraag).toContain('1063 g per stuk');
  expect(uit.url).toBe('/recipes/api/recipes/1625/gewicht-keuze/?product=1890&gewicht=1000');
  expect(uit.na).toBeNull();
});

test('receptzoeker: een laat antwoord zonder filter overschrijft de gefilterde lijst niet', async ({ page }) => {
  await page.goto('/');
  const uit = await page.evaluate(async () => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const c = Object.assign(state.initialProductFormState(), recipe.RecipeMixin);
    const wachtend = {};
    window.fetch = function (url) {
      return new Promise(function (klaar) { wachtend[url] = klaar; });
    };
    const antwoord = (lijst) => ({ json: () => Promise.resolve(lijst) });
    c.recipeQuery = '';
    c.searchRecipe();  // focus: alles, meteen
    await new Promise((r) => setTimeout(r, 10));
    c.recipeQuery = 'KG';
    c.searchRecipe();
    await new Promise((r) => setTimeout(r, 350));
    wachtend['/recipes/api/recipes/?q=KG'](antwoord([{ id: 1625, name: 'KG Busbrood A' }]));
    await new Promise((r) => setTimeout(r, 10));
    wachtend['/recipes/api/recipes/?q='](antwoord([{ id: 1, name: 'Abrikoos/walnootmix' }, { id: 1625, name: 'KG Busbrood A' }]));
    await new Promise((r) => setTimeout(r, 10));
    return c.recipeResults.map((r) => r.name);
  });
  expect(uit).toEqual(['KG Busbrood A']);
});

// Klikproef 11 dec 2026, punt 11: na Ontkoppelen (niet opgeslagen) stond het gewicht nog grijs met
// "Volgt het recept"; typen kon pas na opslaan en opnieuw openen. Weer koppelen zet het terug.
test('ontkoppelen maakt gewicht en stuks meteen te typen; weer koppelen volgt weer het recept', async ({ page }) => {
  await page.goto('/');
  const uit = await page.evaluate(async () => {
    const state = await import('/static/js/products-form/state.js');
    const recipe = await import('/static/js/products-form/recipe.js');
    const dialogs = await import('/static/js/products-form/dialogs.js');
    const c = Object.assign(state.initialProductFormState(), recipe.RecipeMixin, dialogs.DialogsMixin);
    window.fetch = function () { return new Promise(function () {}); };
    // Zoals init.js na laden van KG Busbrood A (1890): recept 1625 per batch, volgt het recept.
    Object.assign(c.product, { id: 1890, recipe: 1625, recipe_name: 'KG Busbrood A', weight_grams: 1063, stuks_per_batch: 100, volgt_recept: true });
    c.volgtReceptGeladen = true;
    c.isNew = false;
    const geladen = c.product.volgt_recept;
    c.unlinkRecipe();
    const los = { volgt: c.product.volgt_recept, recept: c.product.recipe };
    c.selectRecipe({ id: 1625, name: 'KG Busbrood A', ingredients_text: '', allergens: [], allergen_labels: [], batch_invoer: true });
    return { geladen, los, weer: c.product.volgt_recept };
  });
  expect(uit).toEqual({ geladen: true, los: { volgt: false, recept: null }, weer: true });
});
