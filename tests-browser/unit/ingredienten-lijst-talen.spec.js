// Browser-unit-test voor static/js/ingredient-manager.js in de paginataal (BO07T006, BO07T007).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Ingredientnamen zijn eigen inhoud en blijven staan.

const { test, expect } = require('@playwright/test');

const DE = {
  'Kostprijs: %(oud)s → %(nieuw)s': 'Selbstkosten: %(oud)s → %(nieuw)s',
  'Allergenen: %(lijst)s': 'Allergene: %(lijst)s',
  'Naam: %(oud)s → %(nieuw)s': 'Name: %(oud)s → %(nieuw)s',
  'Categorie: %(oud)s → %(nieuw)s': 'Kategorie: %(oud)s → %(nieuw)s',
  'Voedingswaarden bijgewerkt': 'Nährwerte aktualisiert',
  'Aandacht nodig: %(onderdelen)s ontbreekt': 'Handlungsbedarf, es fehlt: %(onderdelen)s',
  '%(nummer)s van %(totaal)s': '%(nummer)s von %(totaal)s',
  'Ingrediënt opgeslagen': 'Zutat gespeichert',
  'Ingrediënt archiveren': 'Zutat archivieren',
  Archiveren: 'Archivieren',
  'Weet je zeker dat je “%(naam)s” wilt archiveren?': 'Möchtest du „%(naam)s“ wirklich archivieren?',
  'Ingrediëntnaam is verplicht': 'Der Name der Zutat ist erforderlich',
  'Voedingswaarden automatisch ingevuld': 'Nährwerte automatisch ausgefüllt',
  'Ingrediënt aangemaakt. %(details)s': 'Zutat angelegt. %(details)s',
  'Ingrediënt aangemaakt': 'Zutat angelegt',
  'Ingrediënt “%(naam)s” bestaat al': 'Die Zutat „%(naam)s“ existiert bereits',
  'Aanmaken mislukt': 'Anlegen fehlgeschlagen',
  zojuist: 'gerade eben',
};
const DE_CTX = {
  'ontbrekend onderdeel van een ingrediënt\u0004allergenen': 'Allergene',
  'ontbrekend onderdeel van een ingrediënt\u0004prijs': 'Preis',
  'ontbrekend onderdeel van een ingrediënt\u0004voedingswaarden': 'Nährwerte',
};
const DE_PL = {
  '%(aantal)s min geleden': ['vor %(aantal)s Minute', 'vor %(aantal)s Min.'],
  '%(aantal)s uur geleden': ['vor %(aantal)s Stunde', 'vor %(aantal)s Stunden'],
  '%(aantal)s dag geleden': ['vor %(aantal)s Tag', 'vor %(aantal)s Tagen'],
  '%(aantal)s maand geleden': ['vor %(aantal)s Monat', 'vor %(aantal)s Monaten'],
  'Dit ingrediënt wordt gebruikt in %(aantal)s actief recept. Weet je het zeker?': [
    'Diese Zutat wird in %(aantal)s aktivem Rezept verwendet. Bist du sicher?',
    'Diese Zutat wird in %(aantal)s aktiven Rezepten verwendet. Bist du sicher?',
  ],
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus, DE_PL, DE_CTX]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => DE_CTX[c + '\u0004' + s] || s,
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : n === 1 ? een : meer),
      };
    }
    window.loadWeetje = () => Promise.resolve(null);
  }, [taal, catalogus, DE_PL, DE_CTX]);
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/ingredient-manager.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const c = window.ingredientManager();
    const uit = { toasts: [], bevestig: [] };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig.push([o.title, o.desc, o.confirmText]); };
    c._csrf = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 20));
    uit.delta = window.formatChangelogDelta({
      cost_per_kg: { old: '1.5', new: '2' },
      allergens: { old: [], new: ['gluten'] },
      name: { old: 'Bloem', new: 'Meel' },
      category: { old: 'meel', new: 'zuivel' },
      nutrition: true,
    });
    c.ingredients = [{ id: 1, name: 'A' }, { id: 2, name: 'B' }, { id: 3, name: 'C' }];
    c.qvIndex = 1;
    uit.teller = c.qvCounter;
    uit.reden = c.attentionReason({ allergens: [], allergen_free: false, cost_per_kg: null, nutrition_complete: false });
    const nu = Date.now();
    uit.wanneer = [10e3, 5 * 60e3, 3 * 3600e3, 1 * 86400e3, 5 * 86400e3, 65 * 86400e3].map((ms) => c.qvTimeAgo(new Date(nu - ms).toISOString()));
    c.qvData = { id: 1, name: 'Bloem', active_recipe_count: 1 };
    c.archiveIngredient();
    c.qvData = { id: 1, name: 'Bloem', active_recipe_count: 4 };
    c.archiveIngredient();
    c.qvData = { id: 1, name: 'Bloem', active_recipe_count: 0 };
    c.archiveIngredient();
    c.createForm = { name: '' };
    c.saveNewIngredient();
    c.openQuickView = () => {};
    c.allergenLabel = (code) => code;
    const antwoord = (status, waarde) => () => Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(waarde) });
    c.createForm = { name: 'Bloem' };
    window.fetch = antwoord(201, { id: 9, name: 'Bloem', allergens: [], auto_allergens: ['gluten'], auto_nutrition: true });
    c.saveNewIngredient();
    await wacht();
    window.fetch = antwoord(201, { id: 9, name: 'Bloem', allergens: [] });
    c.saveNewIngredient();
    await wacht();
    window.fetch = antwoord(409, { id: 9, name: 'Bloem' });
    c.saveNewIngredient();
    await wacht();
    window.fetch = () => Promise.reject(new Error('uit'));
    c.saveNewIngredient();
    await wacht();
    return uit;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.delta).toEqual([
    'Kostprijs: € 1,50 → € 2,00',
    'Allergenen: +gluten',
    'Naam: Bloem → Meel',
    'Categorie: meel → zuivel',
    'Voedingswaarden bijgewerkt',
  ]);
  expect(t.teller).toBe('2 van 3');
  expect(t.reden).toBe('Aandacht nodig: allergenen, prijs ontbreekt');
  expect(t.wanneer).toEqual(['zojuist', '5 min geleden', '3 uur geleden', '1 dag geleden', '5 dagen geleden', '2 maanden geleden']);
  expect(t.bevestig).toEqual([
    ['Ingrediënt archiveren', 'Dit ingrediënt wordt gebruikt in 1 actief recept. Weet je het zeker?', 'Archiveren'],
    ['Ingrediënt archiveren', 'Dit ingrediënt wordt gebruikt in 4 actieve recepten. Weet je het zeker?', 'Archiveren'],
    ['Ingrediënt archiveren', 'Weet je zeker dat je “Bloem” wilt archiveren?', 'Archiveren'],
  ]);
  expect(t.toasts).toEqual([
    'Ingrediëntnaam is verplicht',
    'Ingrediënt aangemaakt. Allergenen: gluten. Voedingswaarden automatisch ingevuld',
    'Ingrediënt aangemaakt',
    'Ingrediënt “Bloem” bestaat al',
    'Aanmaken mislukt',
  ]);
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.delta).toEqual([
    'Selbstkosten: 1,50\u00a0€ → 2,00\u00a0€',
    'Allergene: +gluten',
    'Name: Bloem → Meel',
    'Kategorie: meel → zuivel',
    'Nährwerte aktualisiert',
  ]);
  expect(t.teller).toBe('2 von 3');
  expect(t.reden).toBe('Handlungsbedarf, es fehlt: Allergene, Preis');
  expect(t.wanneer).toEqual(['gerade eben', 'vor 5 Min.', 'vor 3 Stunden', 'vor 1 Tag', 'vor 5 Tagen', 'vor 2 Monaten']);
  expect(t.bevestig).toEqual([
    ['Zutat archivieren', 'Diese Zutat wird in 1 aktivem Rezept verwendet. Bist du sicher?', 'Archivieren'],
    ['Zutat archivieren', 'Diese Zutat wird in 4 aktiven Rezepten verwendet. Bist du sicher?', 'Archivieren'],
    ['Zutat archivieren', 'Möchtest du „Bloem“ wirklich archivieren?', 'Archivieren'],
  ]);
  expect(t.toasts).toEqual([
    'Der Name der Zutat ist erforderlich',
    'Zutat angelegt. Allergene: gluten. Nährwerte automatisch ausgefüllt',
    'Zutat angelegt',
    'Die Zutat „Bloem“ existiert bereits',
    'Anlegen fehlgeschlagen',
  ]);
});

// Categorie met naam in plaats van de interne sleutel (commitplan backoffice_nalooplijst COMMIT_22a).
// De pagina geeft de keuzes in de schermtaal mee; het script zoekt daar het label bij de sleutel.
const KEUZES = {
  nl: [{ value: 'bloem', label: 'Bloem/Meel' }, { value: 'gist_desem', label: 'Gist/Desem' }],
  de: [{ value: 'bloem', label: 'Mehl' }, { value: 'gist_desem', label: 'Hefe/Sauerteig' }],
};

function categorieen(page, keuzes) {
  return page.evaluate((keuzes) => {
    const c = window.ingredientManager();
    c.categories = keuzes;
    const wijziging = { category: { old: 'bloem', new: 'gist_desem' } };
    return {
      lijst: [c.categorieNaam('gist_desem'), c.categorieNaam('bloem')],
      onbekend: [c.categorieNaam('zuivel'), c.categorieNaam(''), c.categorieNaam(null), c.categorieNaam(undefined)],
      log: c.formatDelta(wijziging),
      logOnbekend: c.formatDelta({ category: { old: null, new: 'zuivel' } }),
      zonderKeuzes: window.formatChangelogDelta(wijziging),
    };
  }, keuzes);
}

test('categorie: het label uit de keuzes, in lijst, snelpaneel en wijzigingslog (NL)', async ({ page }) => {
  await boot(page, 'nl', null);
  const r = await categorieen(page, KEUZES.nl);
  expect(r.lijst).toEqual(['Gist/Desem', 'Bloem/Meel']);
  expect(r.log).toEqual(['Categorie: Bloem/Meel → Gist/Desem']);
  // Een onbekende of lege sleutel valt terug op de sleutel zelf en breekt niets.
  expect(r.onbekend).toEqual(['zuivel', '', '', '']);
  expect(r.logOnbekend).toEqual(['Categorie:  → zuivel']);
  expect(r.zonderKeuzes).toEqual(['Categorie: bloem → gist_desem']);
});

test('categorie: het label uit de keuzes, in lijst, snelpaneel en wijzigingslog (DE)', async ({ page }) => {
  await boot(page, 'de', DE);
  const r = await categorieen(page, KEUZES.de);
  expect(r.lijst).toEqual(['Hefe/Sauerteig', 'Mehl']);
  expect(r.log).toEqual(['Kategorie: Mehl → Hefe/Sauerteig']);
  expect(r.onbekend).toEqual(['zuivel', '', '', '']);
});

test('categorie: de templates tonen nergens meer de ruwe sleutel', async ({ page }) => {
  await page.goto('/');
  const [lijst, paneel] = await page.evaluate(async () => Promise.all([
    fetch('/templates/recipes/ingredient_list.html').then((r) => r.text()),
    fetch('/templates/recipes/_qv_ingredient.html').then((r) => r.text()),
  ]));
  expect(lijst).toContain('x-text="categorieNaam(ing.category)"');
  expect(lijst).not.toContain('x-text="ing.category"');
  // Snelpaneel: de kop en het blok bovenaan.
  expect(paneel.split('x-text="categorieNaam(qvData.category)"')).toHaveLength(3);
  expect(paneel).not.toContain('category.toUpperCase()');
});

// NL-23h: kostprijs per kilo in dezelfde notatie als het filter `bedrag` (duizendpunt in nl), in
// het wijzigingslog en in de `x-text` van de lijst en het snelpaneel.
function kostprijzen(page) {
  return page.evaluate(async () => {
    const log = (oud, nieuw) => window.formatChangelogDelta({ cost_per_kg: { old: oud, new: nieuw } })[0];
    const uit = { log: [log('1128.55', '2500'), log('-1128.55', null), log(null, '4.5')], scherm: {} };
    for (const pad of ['recipes/ingredient_list.html', 'recipes/_qv_ingredient.html']) {
      const html = await (await fetch('/templates/' + pad)).text();
      const expressies = Array.from(html.matchAll(/x-text="([^"]*BoBedrag[^"]*)"/g)).map((m) => m[1]);
      uit.scherm[pad] = expressies.map((e) => ['1128.55', '-1128.55'].map((prijs) => {
        const rij = { cost_per_kg: prijs };
        return new Function('ing', 'qvData', 'return ' + e + ';')(rij, rij);
      }));
    }
    return uit;
  });
}

test('NL-23h NL: kostprijs met duizendpunt en minteken, in log, lijst en snelpaneel', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await kostprijzen(page);
  expect(t.log).toEqual(['Kostprijs: € 1.128,55 → € 2.500,00', 'Kostprijs: -€ 1.128,55 → \u2013', 'Kostprijs: \u2013 → € 4,50']);
  const rij = ['€ 1.128,55', '-€ 1.128,55'];
  expect(t.scherm['recipes/ingredient_list.html']).toEqual([rij, rij]);
  expect(t.scherm['recipes/_qv_ingredient.html']).toEqual([rij]);
});

test('NL-23h EN en FR: kostprijs volgt de paginataal', async ({ page }) => {
  await boot(page, 'en', null);
  let t = await kostprijzen(page);
  expect(t.log[0]).toBe('Kostprijs: €1,128.55 → €2,500.00');
  expect(t.scherm['recipes/_qv_ingredient.html']).toEqual([['€1,128.55', '-€1,128.55']]);
  await boot(page, 'fr', null);
  t = await kostprijzen(page);
  expect(t.scherm['recipes/ingredient_list.html'][0]).toEqual(['1\u00a0128,55\u00a0€', '-1\u00a0128,55\u00a0€']);
});

// R13b, tekst akkoord productowner 8 dec (1a): van of naar bloem in het venster, alleen met recepten.
test('bloemmelding bij wijzigen: alleen bij een wissel van of naar bloem en n >= 1', async ({ page }) => {
  await boot(page, 'nl', null);
  const r = await page.evaluate(() => {
    const c = window.ingredientManager();
    const zet = (oud, nieuw, n, modus) => {
      c.qvMode = modus || 'edit';
      c._editBackup = { category: oud };
      c.qvData = { id: 1, category: nieuw, active_recipe_count: n };
      return c.qvBloemMelding();
    };
    return [
      zet('overig', 'bloem', 3), zet('bloem', 'zout', 1), zet('overig', 'bloem', 0),
      zet('overig', 'vet', 3), zet('bloem', 'bloem', 3), zet('overig', 'bloem', 3, 'detail'),
    ];
  });
  expect(r).toEqual([
    'Dit ingrediënt staat in 3 recepten. Daar telt het pas anders als je het in dat recept opnieuw kiest.',
    'Dit ingrediënt staat in 1 recept. Daar telt het pas anders als je het in dat recept opnieuw kiest.',
    '', '', '', '',
  ]);
});
