// Browser-unit-test voor de teksten van het recept-detail (static/js/sheets/recipe-detail/) in de
// paginataal (BO07T018 en verder). NL blijft woordelijk gelijk (ook zonder catalogus); DE krijgt hele
// zinnen uit de catalogus. Receptnamen zijn eigen inhoud en blijven staan.

const { test, expect } = require('@playwright/test');

const DE = {
  '“%(naam)s” aangemaakt': '„%(naam)s“ angelegt',
  '“%(naam)s” gearchiveerd': '„%(naam)s“ archiviert',
  'Dupliceren mislukt': 'Duplizieren fehlgeschlagen',
  'Dupliceren mislukt: %(fout)s': 'Duplizieren fehlgeschlagen: %(fout)s',
  'Recept archiveren': 'Rezept archivieren',
  'Weet je zeker dat je “%(naam)s” wilt archiveren?': 'Möchtest du „%(naam)s“ wirklich archivieren?',
  Archiveren: 'Archivieren',
  'Archiveren mislukt: %(fout)s': 'Archivieren fehlgeschlagen: %(fout)s',
  'Geef het nieuwe subrecept eerst een naam': 'Gib dem neuen Unterrezept zuerst einen Namen',
  'Geef het recept eerst een naam': 'Gib dem Rezept zuerst einen Namen',
  'Recept opgeslagen!': 'Rezept gespeichert!',
  'Opslaan mislukt: %(fout)s': 'Speichern fehlgeschlagen: %(fout)s',
};

async function boot(page, taal, catalogus) {
  await page.goto('/static/js/sheets/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
  }, [taal, catalogus]);
}

function teksten(page) {
  return page.evaluate(async () => {
    const uit = { toasts: [], bevestig: null };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig = [o.title, o.desc, o.confirmText]; o.onConfirm(); };
    window.fetch = async () => ({ ok: true, status: 200, json: async () => ({ id: 2, name: 'Desembrood (kopie)', redirect_url: '#x' }) });
    const acties = await import('/static/js/sheets/recipe-detail/actions.js');
    const opslaan = await import('/static/js/sheets/recipe-detail/save.js');
    const kiezer = await import('/static/js/sheets/recipe-detail/picker.js');
    const ctx = Object.assign({}, acties.actionsMixin, opslaan.saveMixin, kiezer.pickerMixin, {
      recipeId: 1,
      recipeName: 'Desembrood',
      pickerNewName: '',
      _navigate: () => {},
    });
    await ctx.duplicateRecipe();
    ctx.confirmArchiveRecipe();
    await new Promise((r) => setTimeout(r, 20));
    window.fetch = async () => { throw new Error('geen verbinding'); };
    await ctx.duplicateRecipe();
    ctx.recipeId = 1;
    await ctx._archiveRecipe();
    ctx.recipeName = '';
    await ctx.saveNew();
    await ctx.createSubrecipe();
    return uit;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.bevestig).toEqual(['Recept archiveren', 'Weet je zeker dat je “Desembrood” wilt archiveren?', 'Archiveren']);
  expect(t.toasts).toEqual([
    '“Desembrood (kopie)” aangemaakt',
    '“Desembrood” gearchiveerd',
    'Dupliceren mislukt: geen verbinding',
    'Archiveren mislukt: geen verbinding',
    'Geef het recept eerst een naam',
    'Geef het nieuwe subrecept eerst een naam',
  ]);
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.bevestig).toEqual(['Rezept archivieren', 'Möchtest du „Desembrood“ wirklich archivieren?', 'Archivieren']);
  expect(t.toasts).toEqual([
    '„Desembrood (kopie)“ angelegt',
    '„Desembrood“ archiviert',
    'Duplizieren fehlgeschlagen: geen verbinding',
    'Archivieren fehlgeschlagen: geen verbinding',
    'Gib dem Rezept zuerst einen Namen',
    'Gib dem neuen Unterrezept zuerst einen Namen',
  ]);
});

// Rolnamen en batchhints (BO07T019).
const DE2 = {
  Voorbereiding: 'Vorbereitung',
  Afwerking: 'Fertigstellung',
  Basisdeeg: 'Grundteig',
  Subrecept: 'Unterrezept',
  'Hoofddeeg · dit recept': 'Hauptteig · dieses Rezept',
  'batch vereist getypte grammen in de structuur': 'Batch erfordert eingetippte Gramm in der Struktur',
  'vul een batchgrootte in': 'gib eine Batchgröße ein',
  'afgeleid uit jouw recept: %(gram)s g deeg / %(aantal)s stuks': 'abgeleitet aus deinem Rezept: %(gram)s g Teig / %(aantal)s Stück',
  '1 batch = %(gram)s g (jouw getypte grammen)': '1 Batch = %(gram)s g (deine eingetippten Gramm)',
};

function detail(page) {
  return page.evaluate(async () => {
    const uit = {};
    window.Alpine = { data: (naam, fn) => { window.__detail = fn; } };
    window.showToast = () => {};
    await import('/static/js/sheets/recipe-detail/index.js');
    document.dispatchEvent(new Event('alpine:init'));
    const c = window.__detail();
    uit.rollen = [
      c.roleLabel({ type: 'voorbereiding', linked_recipe_id: 5 }),
      c.roleLabel({ type: 'afwerking' }),
      c.roleLabel({ type: 'basisdeeg' }),
      c.roleLabel({ type: 'hoofddeeg' }),
      c.roleLabel({ type: 'hoofddeeg', linked_recipe_id: 7 }),
    ];
    c.batchGrams = () => 0;
    uit.leeg = [c.batchDerivedLabel(), c.batchGewichtLabel()];
    c.batchGrams = () => 1200;
    c.quantity = 0;
    uit.geenBatch = c.batchDerivedLabel();
    c.quantity = 12;
    uit.hint = [c.batchDerivedLabel(), c.batchGewichtLabel()];
    return uit;
  });
}

test('NL rolnamen en batchhints blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await detail(page);
  expect(t.rollen).toEqual(['Voorbereiding', 'Afwerking', 'Basisdeeg', 'Hoofddeeg · dit recept', 'Subrecept']);
  expect(t.leeg).toEqual(['batch vereist getypte grammen in de structuur', 'batch vereist getypte grammen in de structuur']);
  expect(t.geenBatch).toBe('vul een batchgrootte in');
  expect(t.hint[0]).toMatch(/^afgeleid uit jouw recept: 1\.?200 g deeg \/ 12 stuks$/);
  expect(t.hint[1]).toMatch(/^1 batch = 1\.?200 g \(jouw getypte grammen\)$/);
});

test('DE rolnamen en batchhints uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE2);
  const t = await detail(page);
  expect(t.rollen).toEqual(['Vorbereitung', 'Fertigstellung', 'Grundteig', 'Hauptteig · dieses Rezept', 'Unterrezept']);
  expect(t.leeg).toEqual(['Batch erfordert eingetippte Gramm in der Struktur', 'Batch erfordert eingetippte Gramm in der Struktur']);
  expect(t.geenBatch).toBe('gib eine Batchgröße ein');
  expect(t.hint[0]).toMatch(/^abgeleitet aus deinem Rezept: 1\.?200 g Teig \/ 12 Stück$/);
  expect(t.hint[1]).toMatch(/^1 Batch = 1\.?200 g \(deine eingetippten Gramm\)$/);
});

// Variant van deeg koppelen en ontkoppelen (BO07T020).
const DE3 = {
  'Gekoppeld als variant van %(naam)s': 'Als Variante von %(naam)s verknüpft',
  'het gekozen deeg': 'dem gewählten Teig',
  'Koppelen mislukt: %(fout)s': 'Verknüpfen fehlgeschlagen: %(fout)s',
  'Basisdeeg ontkoppelen?': 'Grundteig entkoppeln?',
  'De ingredienten van "%(bron)s" worden als eigen regels in dit recept overgenomen. Het recept rekent daarna identiek door, maar is niet meer gekoppeld.': 'Die Zutaten von „%(bron)s“ werden als eigene Zeilen in dieses Rezept übernommen. Das Rezept rechnet danach identisch weiter, ist aber nicht mehr verknüpft.',
  Ontkoppelen: 'Entkoppeln',
  'Basisdeeg ontkoppeld': 'Grundteig entkoppelt',
  'Ontkoppelen mislukt: %(fout)s': 'Entkoppeln fehlgeschlagen: %(fout)s',
};

function variant(page) {
  return page.evaluate(async () => {
    const uit = { toasts: [], bevestig: null };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig = [o.title, o.desc, o.confirmText]; o.onConfirm(); };
    const mod = await import('/static/js/sheets/common/basisdeeg_actions.js');
    const ctx = Object.assign({}, mod.basisdeegActionsMixin, {
      recipeId: 1,
      basisdeegBusy: false,
      hasBasisdeeg: () => true,
      basisdeegSourceName: () => 'Desembrood',
    });
    window.setTimeout = () => 0;
    // R13a: eerst het plan (niets weg of erbij: geen dialoog), dan koppelen.
    window.fetch = async () => ({ ok: true, status: 200, json: async () => ({ plan: {} }) });
    await ctx.selectBasisSource({ id: 2, name: 'Spelt' });
    await ctx.selectBasisSource({ id: 2 });
    ctx.ontkoppelBasisdeeg();
    await new Promise((r) => { window.__echteTimeout = 0; r(); });
    await Promise.resolve();
    window.fetch = async () => { throw new Error('geen verbinding'); };
    ctx.basisdeegBusy = false;
    await ctx.selectBasisSource({ id: 2, name: 'Spelt' });
    ctx.ontkoppelBasisdeeg();
    await Promise.resolve();
    await Promise.resolve();
    return uit;
  });
}

test('NL variant-meldingen blijven woordelijk gelijk', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await variant(page);
  expect(t.bevestig[0]).toBe('Basisdeeg ontkoppelen?');
  expect(t.bevestig[1]).toBe('De ingredienten van "Desembrood" worden als eigen regels in dit recept overgenomen. Het recept rekent daarna identiek door, maar is niet meer gekoppeld.');
  expect(t.bevestig[2]).toBe('Ontkoppelen');
  expect(t.toasts).toContain('Gekoppeld als variant van Spelt');
  expect(t.toasts).toContain('Gekoppeld als variant van het gekozen deeg');
  expect(t.toasts).toContain('Basisdeeg ontkoppeld');
  expect(t.toasts).toContain('Koppelen mislukt: geen verbinding');
});

test('DE variant-meldingen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE3);
  const t = await variant(page);
  expect(t.bevestig[0]).toBe('Grundteig entkoppeln?');
  expect(t.bevestig[1]).toBe('Die Zutaten von „Desembrood“ werden als eigene Zeilen in dieses Rezept übernommen. Das Rezept rechnet danach identisch weiter, ist aber nicht mehr verknüpft.');
  expect(t.bevestig[2]).toBe('Entkoppeln');
  expect(t.toasts).toContain('Als Variante von Spelt verknüpft');
  expect(t.toasts).toContain('Als Variante von dem gewählten Teig verknüpft');
  expect(t.toasts).toContain('Grundteig entkoppelt');
  expect(t.toasts).toContain('Verknüpfen fehlgeschlagen: geen verbinding');
});

// NL-23h: de kostprijs in het zijpaneel (euro, uit de bundel) in dezelfde notatie als het filter
// `bedrag`, via static/js/backoffice/bedrag.js.
async function kostprijs(page, taal) {
  await page.goto('/');
  await page.evaluate((taal) => {
    document.documentElement.setAttribute('lang', taal);
    window.Alpine = { data: (naam, fn) => { window.__recept = fn; } };
  }, taal);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/sheets/recipe-detail.bundle.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(() => {
    const c = window.__recept();
    return ['1128.55', '-1128.55', '0.4567', 4.5, null, 'abc'].map((v) => c.euro(v));
  });
}

test('NL-23h NL: kostprijs met duizendpunt en minteken, streepje zonder bedrag', async ({ page }) => {
  expect(await kostprijs(page, 'nl')).toEqual(['€ 1.128,55', '-€ 1.128,55', '€ 0,46', '€ 4,50', '-', '-']);
});

test('NL-23h DE: kostprijs volgt de paginataal', async ({ page }) => {
  expect((await kostprijs(page, 'de')).slice(0, 2)).toEqual(['1.128,55\u00a0€', '-1.128,55\u00a0€']);
});

test('desem-scherm noemt het eigen blok naar het recept en de link zegt waar hij heen gaat', async ({ page }) => {
  // Ruben (Zaaikamer, 3 dec 2026) las "Hoofddeeg · dit recept" op de desempagina als zijn croissantdeeg.
  await boot(page, 'nl', null);
  const t = await page.evaluate(async () => {
    window.Alpine = { data: (naam, fn) => { window.__detail = fn; } };
    window.showToast = () => {};
    await import('/static/js/sheets/recipe-detail/index.js');
    document.dispatchEvent(new Event('alpine:init'));
    const c = window.__detail();
    const eigen = { type: 'hoofddeeg', name: 'Hoofddeeg' };
    const uit = { gewoon: [c.blokNaam(eigen), c.roleLabel(eigen)] };
    c.lastDetail = { name: 'Tarwedesem', used_in: { recipes: [{ id: 1 }, { id: 2 }, { id: 3 }] } };
    uit.desem = [c.blokNaam(eigen), c.roleLabel(eigen)];
    c.lastDetail = { name: 'Tarwedesem', used_in: { recipes: [{ id: 1 }] } };
    uit.een = c.roleLabel(eigen);
    uit.links = [
      c.openLinkTekst({ name: 'Tarwedesem', linked_recipe_id: 9, used_in_count: 7 }),
      c.openLinkTekst({ name: 'Poolish', linked_recipe_id: 8, used_in_count: 1 }),
    ];
    return uit;
  });
  expect(t.gewoon).toEqual(['Hoofddeeg', 'Hoofddeeg · dit recept']);
  // Fixronde klikproef 9 dec, punt 7: "gebruikt in n recepten" staat al in de band en de zijbalk.
  expect(t.desem).toEqual(['Tarwedesem', '']);
  expect(t.een).toBe('');
  expect(t.links).toEqual(['Tarwedesem apart openen · geldt voor 7 recepten', 'Poolish apart openen']);
});

test('desemband zegt waar je bent en geeft een knop terug naar het recept waar je vandaan kwam', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await page.evaluate(async () => {
    window.Alpine = { data: (naam, fn) => { window.__detail = fn; } };
    window.showToast = () => {};
    await import('/static/js/sheets/recipe-detail/index.js');
    document.dispatchEvent(new Event('alpine:init'));
    const c = window.__detail();
    c.recipeId = 3;
    c.inLeesStand = () => true;  // Bekijken
    const uit = { link: c.openUrl({ linked_recipe_id: 1 }) };
    c.lastDetail = { name: 'Roggedesem', used_in: { recipes: [{ id: 3, name: 'Liberté' }, { id: 22, name: 'Pain de campagne' }] } };
    uit.band = c.desemBandTekst();
    uit.zonderVan = c.terugRecept();
    history.replaceState(null, '', location.pathname + '?van=3');
    uit.terug = c.terugTekst();
    history.replaceState(null, '', location.pathname + '?van=99');
    uit.vreemdeVan = c.terugRecept();
    c.lastDetail = { name: 'Poolish', used_in: { recipes: [{ id: 3, name: 'Liberté' }] } };
    uit.een = c.desemBandTekst();
    // Bij wijzigen zegt de regel boven de opslagknop (V-gevolg) het: de band zwijgt dan.
    c.inLeesStand = () => false;
    uit.proef = [c.vGevolgTekst() !== '', c.desemBandTekst()];
    c.inLeesStand = () => true;
    uit.bekijken = c.desemBandTekst() !== '';
    // Een gewoon recept (nergens in gebruikt) heeft geen band.
    c.lastDetail = { name: 'Desembrood', used_in: { recipes: [] } };
    uit.gewoon = c.desemBandTekst();
    return uit;
  });
  expect(t.link).toBe('/recipes/1/?van=3');
  expect(t.band).toBe('Je zit in Roggedesem, gebruikt in 2 recepten. Wat je hier wijzigt, geldt voor al die recepten.');
  expect(t.zonderVan).toBeNull();
  expect(t.terug).toBe('Terug naar Liberté');
  expect(t.vreemdeVan).toBeNull();
  expect(t.een).toBe('Je zit in Poolish, gebruikt in 1 ander recept. Wat je hier wijzigt, geldt ook daar.');
  expect(t.proef).toEqual([true, '']);
  expect(t.bekijken).toBe(true);
  expect(t.gewoon).toBe('');
});
