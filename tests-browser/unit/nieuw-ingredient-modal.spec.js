// Modal "Nieuw ingrediënt" (static/js/nieuw-ingredient-modal.js): bedoel-je, soort, allergenen eenmaal
// bevestigen, voeding of later, prijs optioneel, Annuleren, Aanvullen, en volledig scherm op 390 breed.
// Alle verzoeken zijn gestubd; er draait geen server.

const { test, expect } = require('@playwright/test');

const SOORTEN = ['bloem', 'vloeistof', 'vet', 'zout', 'gist_desem', 'overig'].map((code) => ({ code, label: code }));
const OPTIES = ['gluten', 'nuts', 'peanuts', 'milk'].map((code) => ({ code, label: code }));

const NOTENMIX = {
  name: 'Notenmix Jan', bestaat: null, bedoel: null, category: 'overig', category_herkend: false,
  allergens: ['nuts'], vragen: [{ code: 'peanuts', vraag: 'Zit er pinda in?' }],
  nevo: { label: 'Walnoten' }, soorten: SOORTEN, allergen_opties: OPTIES,
};
const TONKA = {
  name: 'Tonkabonen', bestaat: null, bedoel: null, category: 'overig', category_herkend: false,
  allergens: [], vragen: [], nevo: null, soorten: SOORTEN, allergen_opties: OPTIES,
};
const MANITOBA = {
  name: 'Manitoba bloem', bestaat: null, bedoel: { id: 7, name: 'Manitobabloem' }, category: 'bloem',
  category_herkend: true, allergens: ['gluten'], vragen: [], nevo: null, soorten: SOORTEN, allergen_opties: OPTIES,
};

async function start(page) {
  await page.goto('/static/js/sheets/');
  await page.addStyleTag({ url: '/static/css/backoffice/bo-modal.css' });
  await page.addStyleTag({ url: '/static/css/backoffice/nieuw-ingredient-modal.css' });
  await page.addScriptTag({ url: '/static/js/nieuw-ingredient-modal.js' });
  await page.evaluate(() => {
    window.__posts = [];
    window.fetch = (url, opties) => {
      const o = opties || {};
      if (o.method === 'POST') {
        const body = JSON.parse(o.body);
        window.__posts.push({ url, body });
        const fout = body.cost_per_kg === 'fout';
        return Promise.resolve({
          ok: !fout, status: fout ? 400 : 201,
          json: () => Promise.resolve(fout ? { error: 'Nee' } : { id: 42, name: body.name || 'x', category: body.category, allergens: body.allergens, allergenen_onbevestigd: !body.allergens_bevestigd, cost_per_kg: body.cost_per_kg || null, allergen_free: !!body.allergen_free }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    };
  });
}

function open(page, opties) {
  return page.evaluate((o) => { window.__klaar = undefined; window.NieuwIngredientModal.open(o).then((r) => { window.__klaar = r === null ? 'null' : r; }); }, opties);
}

test('Notenmix: de pinda-vraag beantwoorden bevestigt, dan Toevoegen met de juiste aanmaak', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Notenmix Jan', voorstel: NOTENMIX });
  await expect(page.locator('.nim-kaart')).toBeVisible();
  await expect(page.locator('.nim-chip[role=radio][aria-checked=true]')).toHaveText('overig');
  await expect(page.locator('.nim-chip', { hasText: 'nuts' })).toHaveClass(/is-aan/);
  await expect(page.getByRole('button', { name: 'Allergenen kloppen' })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Toevoegen, allergenen nog open' })).toBeVisible();
  // Aanklikken is bevestigen (klikronde productowner 8 dec 2026): geen tweede knop.
  await page.locator('.nim-vraag .nim-chip', { hasText: 'Nee' }).click();
  await expect(page.getByRole('button', { name: '✓ Allergenen bevestigd' })).toBeVisible();
  await page.getByRole('button', { name: 'Toevoegen', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.__klaar)).toBeTruthy();
  const post = await page.evaluate(() => window.__posts[0]);
  expect(post.url).toBe('/recipes/api/ingredients/create/');
  expect(post.body).toMatchObject({
    name: 'Notenmix Jan', category: 'overig', categorie_gekozen: true, allergens: ['nuts'],
    allergen_free: false, allergens_bevestigd: true, auto_allergenen: false, auto_voeding: true,
  });
  expect(post.body.cost_per_kg).toBeUndefined();
});

test('pinda met Ja komt erbij; voeding later zet auto_voeding uit', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Notenmix Jan', voorstel: NOTENMIX });
  await page.locator('.nim-vraag .nim-chip', { hasText: 'Ja' }).click();
  await page.locator('.nim-keuze', { hasText: 'Vul ik later aan' }).click();
  await expect(page.locator('.nim-uitleg', { hasText: 'Vul ik later aan' })).toBeVisible();
  await page.getByRole('button', { name: 'Toevoegen', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body.allergens.sort()).toEqual(['nuts', 'peanuts']);
  expect(body.auto_voeding).toBe(false);
});

test('een allergeen aanklikken bevestigt; weer uitzetten tot er niets is maakt het open', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
  await page.getByRole('button', { name: '+ Ander allergeen' }).click();
  await page.locator('.nim-chip', { hasText: 'milk' }).click();
  await expect(page.getByRole('button', { name: '✓ Allergenen bevestigd' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Toevoegen', exact: true })).toBeVisible();
  await page.locator('.nim-chip', { hasText: 'milk' }).first().click();
  await expect(page.getByRole('button', { name: 'Toevoegen, allergenen nog open' })).toBeVisible();
});

test('een herkend voorstel dat de bakker niet aanraakt vraagt nog Allergenen kloppen', async ({ page }) => {
  await start(page);
  const melk = Object.assign({}, TONKA, { name: 'Volle melk', allergens: ['milk'] });
  await open(page, { naam: 'Volle melk', voorstel: melk });
  await expect(page.getByRole('button', { name: 'Toevoegen, allergenen nog open' })).toBeVisible();
  await page.getByRole('button', { name: 'Allergenen kloppen' }).click();
  await expect(page.getByRole('button', { name: 'Toevoegen', exact: true })).toBeVisible();
});

test('Tonkabonen: Bevat geen allergenen bevestigt en gokt niets', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
  await expect(page.locator('.nim-hint')).toBeVisible();
  await page.getByLabel('Bevat geen allergenen').check();
  await expect(page.getByRole('button', { name: 'Toevoegen', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Toevoegen', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body).toMatchObject({ allergens: [], allergen_free: true, allergens_bevestigd: true, auto_voeding: false });
});

test('Toevoegen zonder bevestiging mag, en stuurt allergens_bevestigd false', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
  await page.getByRole('button', { name: 'Toevoegen, allergenen nog open' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body.allergens_bevestigd).toBe(false);
  expect(body.allergen_free).toBe(false);
});

// Koude blik 8 dec 2026, punt 3: "Bevat geen allergenen" met een open vraag is niet bevestigd; de
// knop belooft "allergenen nog open", dus de aanmaak zegt allergens_bevestigd false.
test('Bevat geen allergenen met een open vraag: Toevoegen, allergenen nog open en niet bevestigd', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Couverture puur', voorstel: { ...TONKA, name: 'Couverture puur', vragen: [{ code: 'milk', vraag: 'Zit er melk in?' }] } });
  await page.getByLabel('Bevat geen allergenen').check();
  await page.getByRole('button', { name: 'Toevoegen, allergenen nog open' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body).toMatchObject({ allergen_free: true, allergens_bevestigd: false });
});

test('Aanvullen met een open vraag stuurt allergens_bevestigd false', async ({ page }) => {
  await start(page);
  const ing = { id: 9, name: 'Couverture puur', category: 'overig', allergens: [], allergen_free: false, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: { ...TONKA, name: 'Couverture puur', vragen: [{ code: 'milk', vraag: 'Zit er melk in?' }] } });
  await expect(page.locator('.nim-vraag')).toHaveText(/Zit er melk in\?/);
  await page.getByLabel('Bevat geen allergenen').check();
  await expect(page.locator('.nim-hint')).toBeVisible();
  await page.getByRole('button', { name: 'Opslaan, allergenen nog open' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body).toMatchObject({ allergen_free: true, allergens_bevestigd: false });
});

// Klikproef 9 dec 2026, ronde 2: uit- en weer aanvinken bevestigde zonder de open vraag.
test('Aanvullen: vakje uit en aan bevestigt niet zolang de vraag open is; Nee beantwoorden wel', async ({ page }) => {
  await start(page);
  const ing = { id: 9, name: 'Couverture puur', category: 'overig', allergens: [], allergen_free: true, allergens_unconfirmed: true, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: { ...TONKA, name: 'Couverture puur', vragen: [{ code: 'milk', vraag: 'Zit er melk in?' }] } });
  await page.getByLabel('Bevat geen allergenen').uncheck();
  await page.getByLabel('Bevat geen allergenen').check();
  await expect(page.getByRole('button', { name: 'Opslaan, allergenen nog open' })).toBeVisible();
  await page.locator('.nim-vraag .nim-chip', { hasText: 'Nee' }).click();
  await page.getByRole('button', { name: 'Opslaan', exact: true }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const body = await page.evaluate(() => window.__posts[0].body);
  expect(body).toMatchObject({ allergen_free: true, allergens_bevestigd: true });
});

test('Aanvullen van een bevestigd ingrediënt: vragen staan beantwoord, geen "nog open"', async ({ page }) => {
  await start(page);
  const ing = { id: 9, name: 'Couverture puur', category: 'overig', allergens: [], allergen_free: true, allergens_unconfirmed: false, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: { ...TONKA, name: 'Couverture puur', vragen: [{ code: 'milk', vraag: 'Zit er melk in?' }] } });
  await expect(page.locator('.nim-vraag .nim-chip', { hasText: 'Nee' })).toHaveClass(/is-aan/);
  await expect(page.locator('.nim-hint')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Opslaan', exact: true })).toBeVisible();
});

test('bedoel je: een keuze gebruikt het bestaande ingrediënt zonder aanmaken; Nee, nieuw toont de kaart', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Manitoba bloem', voorstel: MANITOBA });
  // Een ouder antwoord met alleen "bedoel" geeft één knop.
  await expect(page.locator('.nim-bedoel__keuze')).toHaveText(['Manitobabloem']);
  await page.locator('.nim-bedoel__keuze', { hasText: 'Manitobabloem' }).click();
  await expect.poll(() => page.evaluate(() => window.__klaar)).toMatchObject({ id: 7, bestaand: true });
  expect(await page.evaluate(() => window.__posts.length)).toBe(0);

  await open(page, { naam: 'Manitoba bloem', voorstel: MANITOBA });
  await page.getByRole('button', { name: 'Nee, nieuw: Manitoba bloem' }).click();
  await expect(page.locator('.nim-chip[role=radio][aria-checked=true]')).toHaveText('bloem');
  await expect(page.locator('.nim-uitleg').first()).toContainText('meel');
});

test('bedoel je: tot drie suggesties, de eerste heeft de focus en Enter kiest hem', async ({ page }) => {
  await start(page);
  const drie = Object.assign({}, MANITOBA, {
    name: 'Pistache',
    bedoel: { id: 1, name: 'Pistaches' },
    bedoel_lijst: [{ id: 1, name: 'Pistaches' }, { id: 2, name: 'Pistachekern' }, { id: 3, name: 'Pistage' }],
  });
  await open(page, { naam: 'Pistache', voorstel: drie });
  await expect(page.locator('.nim-bedoel__keuze')).toHaveText(['Pistaches', 'Pistachekern', 'Pistage']);
  await expect(page.locator('.nim-bedoel__keuze').first()).toBeFocused();
  await page.keyboard.press('Enter');
  await expect.poll(() => page.evaluate(() => window.__klaar)).toMatchObject({ id: 1, name: 'Pistaches', bestaand: true });
});

test('gearchiveerde naam: geen nieuw ingrediënt, de bakker typt een andere naam', async ({ page }) => {
  await start(page);
  const bezet = Object.assign({}, TONKA, { name: 'Roomboter', gearchiveerd: 'Roomboter' });
  await open(page, { naam: 'Roomboter', voorstel: bezet });
  await expect(page.locator('.nim-zin')).toContainText('gearchiveerd ingrediënt met de naam Roomboter');
  await page.getByRole('button', { name: 'Andere naam typen' }).click();
  await expect.poll(() => page.evaluate(() => window.__klaar)).toBe('null');
  expect(await page.evaluate(() => window.__posts.length)).toBe(0);
});

test('soortuitleg volgt de soort', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
  await page.locator('.nim-chip[role=radio]', { hasText: 'vloeistof' }).click();
  await expect(page.locator('.nim-uitleg').first()).toContainText('water');
  await page.locator('.nim-chip[role=radio]', { hasText: 'bloem' }).click();
  await expect(page.locator('.nim-uitleg').first()).toContainText('meel');
});

test('prijs: komma mag, onzin wordt geweigerd zonder aanmaken', async ({ page }) => {
  await start(page);
  await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
  await page.locator('#nim-prijs').fill('abc');
  await page.getByRole('button', { name: 'Toevoegen, allergenen nog open' }).click();
  await expect(page.locator('.nim-fout')).toBeVisible();
  expect(await page.evaluate(() => window.__posts.length)).toBe(0);
  await page.locator('#nim-prijs').fill('120,50');
  await page.getByRole('button', { name: 'Toevoegen, allergenen nog open' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  expect(await page.evaluate(() => window.__posts[0].body.cost_per_kg)).toBe('120.50');
});

test('Annuleren, kruisje en Escape geven null en maken niets aan', async ({ page }) => {
  await start(page);
  for (const hoe of ['knop', 'kruis', 'escape']) {
    await open(page, { naam: 'Tonkabonen', voorstel: TONKA });
    await expect(page.locator('.nim-kaart')).toBeVisible();
    if (hoe === 'knop') await page.getByRole('button', { name: 'Annuleren' }).click();
    if (hoe === 'kruis') await page.getByRole('button', { name: 'Sluiten' }).click();
    if (hoe === 'escape') await page.keyboard.press('Escape');
    await expect.poll(() => page.evaluate(() => window.__klaar)).toBe('null');
    await expect(page.locator('.nim-kaart')).toHaveCount(0);
  }
  expect(await page.evaluate(() => window.__posts.length)).toBe(0);
});

test('Aanvullen: bestaand ingrediënt bevestigen gaat via de update-API', async ({ page }) => {
  await start(page);
  const ing = { id: 9, name: 'Notenmix Jan', category: 'overig', allergens: ['nuts'], allergen_free: false, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: { ...NOTENMIX, vragen: [] } });
  await expect(page.locator('#nim-titel')).toContainText('Aanvullen');
  await expect(page.locator('.nim-keuzes')).toHaveCount(0);
  await page.getByRole('button', { name: 'Allergenen kloppen' }).click();
  await page.getByRole('button', { name: 'Opslaan' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const post = await page.evaluate(() => window.__posts[0]);
  expect(post.url).toBe('/recipes/api/ingredients/9/update/');
  expect(post.body).toMatchObject({ allergens: ['nuts'], allergens_bevestigd: true, category: 'overig' });
});

test('Aanvullen: een onbevestigde notenmix zonder allergenen krijgt Noten uit de naam', async ({ page }) => {
  // Koude blik d89dfcc32 M1: pinda "Nee" plus "Bevat geen allergenen" bevestigde een notenmix als vrij.
  await start(page);
  const ing = { id: 9, name: 'Notenmix Jan', category: 'overig', allergens: [], allergen_free: false, allergens_unconfirmed: true, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: NOTENMIX });
  await expect(page.locator('.nim-chip.is-aan', { hasText: 'nuts' })).toHaveCount(1);
  await expect(page.locator('#nim-geen')).toHaveCount(0);
  await page.getByRole('button', { name: 'Nee' }).click();
  await page.getByRole('button', { name: 'Opslaan' }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const post = await page.evaluate(() => window.__posts[0]);
  expect(post.body.allergens).toEqual(['nuts']);
});

test('Aanvullen: een zeker allergeen (notenmix -> noten) is niet uit te vinken, ook met een open vraag', async ({ page }) => {
  // Klikproef 9 dec 2026, ronde 4: bij "Opslaan, allergenen nog open" kon Noten weer weg.
  await start(page);
  const ing = { id: 9, name: 'Notenmix Jan', category: 'overig', allergens: [], allergen_free: false, allergens_unconfirmed: true, cost_per_kg: null };
  await open(page, { modus: 'aanvullen', ingredient: ing, voorstel: { ...NOTENMIX, zeker: ['nuts'] } });
  const noten = page.locator('.nim-chip', { hasText: 'nuts' });
  await expect(noten).toBeDisabled();
  await noten.click({ force: true });
  await expect(page.locator('.nim-chip.is-aan', { hasText: 'nuts' })).toHaveCount(1);
  await page.getByRole('button', { name: /Opslaan/ }).click();
  await expect.poll(() => page.evaluate(() => window.__posts.length)).toBe(1);
  const post = await page.evaluate(() => window.__posts[0]);
  expect(post.body.allergens).toEqual(['nuts']);
});

test('op 390 breed is de modal volledig scherm', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 });
  await start(page);
  await open(page, { naam: 'Notenmix Jan', voorstel: NOTENMIX });
  const kaart = await page.locator('.nim-kaart').boundingBox();
  expect(Math.round(kaart.width)).toBe(390);
  expect(Math.round(kaart.height)).toBe(800);
  const voet = await page.locator('.nim-voet').boundingBox();
  expect(voet.y + voet.height).toBeLessThanOrEqual(800);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('geen HTML-injectie via de naam', async ({ page }) => {
  await start(page);
  await open(page, { naam: '<img src=x onerror="window.__xss=1">', voorstel: { ...TONKA, name: 'x' } });
  await expect(page.locator('.nim-naam')).toContainText('<img');
  expect(await page.evaluate(() => window.__xss)).toBeUndefined();
});

// Klikronde de productowner 8 dec 2026: het venster gebruikt de bouwstenen van de stijlgids (pills, veld),
// en een gekozen allergeen is leesbaar (waarschuwingspaar, niet donker-amber op effen amber).
test('stijlgids: keuzes zijn pf-allergen-pill, prijsveld is form-input, gekozen allergeen leesbaar', async ({ page }) => {
  await start(page);
  await page.addStyleTag({ content: ':root { --color-warning-bg: #fef3c7; --color-warning-text: #92400e; --color-warning: #d97706; --color-warning-light: #f59e0b; }' });
  await open(page, { naam: 'Notenmix Jan', voorstel: NOTENMIX });
  await expect(page.locator('.nim-chip:not(.pf-allergen-pill)')).toHaveCount(0);
  await expect(page.locator('#nim-prijs')).toHaveClass(/form-input/);
  const noten = page.locator('.pf-allergen-pill.is-selected', { hasText: 'nuts' });
  await expect(noten).toHaveCSS('background-color', 'rgb(254, 243, 199)');
  await expect(noten).toHaveCSS('color', 'rgb(146, 64, 14)');
});
