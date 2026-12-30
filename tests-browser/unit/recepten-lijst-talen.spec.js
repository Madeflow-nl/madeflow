// Browser-unit-test voor static/js/recipe-list.js in de paginataal (BO07T004).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Receptnamen zijn eigen inhoud en blijven staan.

const { test, expect } = require('@playwright/test');

const DE = {
  Samengesteld: 'Zusammengesetzt',
  Simpel: 'Einfach',
  Voorbereiding: 'Vorbereitung',
  Afwerking: 'Fertigstellung',
  Hoofddeeg: 'Hauptteig',
  Basisdeeg: 'Grundteig',
  'Categorie gewijzigd': 'Kategorie geändert',
  'Categorie wijzigen mislukt': 'Kategorie ändern fehlgeschlagen',
  'Kon de allergeen-status niet ophalen': 'Allergenstatus konnte nicht geladen werden',
  'Markeren mislukt': 'Markieren fehlgeschlagen',
  '“%(naam)s” aangemaakt': '„%(naam)s“ angelegt',
  '“%(naam)s” gearchiveerd': '„%(naam)s“ archiviert',
  Archiveren: 'Archivieren',
  'Archiveren mislukt': 'Archivieren fehlgeschlagen',
  'Dupliceren mislukt': 'Duplizieren fehlgeschlagen',
  'Weet je zeker dat je “%(naam)s” wilt archiveren?': 'Möchtest du „%(naam)s“ wirklich archivieren?',
};
const DE_PL = {
  '%(aantal)s ingredient als gecontroleerd allergeen-vrij gemarkeerd': [
    '%(aantal)s Zutat als geprüft allergenfrei markiert',
    '%(aantal)s Zutaten als geprüft allergenfrei markiert',
  ],
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus, DE_PL]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        ngettext: (een, meer, n) => (DE_PL[een] ? DE_PL[een][n === 1 ? 0 : 1] : n === 1 ? een : meer),
      };
    }
    window.Alpine = { data: (naam, fn) => { window.__lijst = fn; } };
  }, [taal, catalogus, DE_PL]);
  await page.addScriptTag({ url: '/static/js/recipe-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page, mislukt) {
  return page.evaluate(async (mislukt) => {
    const c = window.__lijst();
    const uit = { toasts: [], bevestig: null };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => { uit.bevestig = [o.title, o.desc, o.confirmText]; o.onConfirm(); };
    c.closeMenu = () => {};
    c.closeActionSheet = () => {};
    c._csrfToken = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 20));
    c.qvData = { components: [], nested_compositions: [] };
    uit.simpel = c.qvType;
    c.qvData = { components: [{}], nested_compositions: [] };
    uit.samengesteld = c.qvType;
    uit.rollen = ['voorbereiding', 'hoofddeeg', 'afwerking', 'basisdeeg'].map((r) => c._roleLabel(r));
    c.recipes = [{ id: 1, name: 'Desembrood', category_name: null }];
    const antwoord = (ok, waarde) => () => Promise.resolve({ ok, json: () => Promise.resolve(waarde) });
    window.fetch = antwoord(!mislukt, { name: 'Desembrood (kopie)', redirect_url: '#', category_name: 'Brood', category_color: '#000', marked: 3 });
    await c.changeCategory(1, 2);
    await c.duplicateRecipe(1);
    c.confirmArchive({ id: 1, name: 'Desembrood' });
    await wacht();
    window.fetch = antwoord(true, { marked: 1 });
    c.allergenList = [{ id: 5 }, { id: 6 }];
    c.allergenRecipe = { allergen_total: 2, allergen_complete: 0 };
    await c._markAllergenFree([5]);
    window.fetch = antwoord(true, { marked: 3 });
    c.allergenList = [{ id: 5 }, { id: 6 }, { id: 7 }, { id: 8 }];
    await c._markAllergenFree([5, 6, 7]);
    window.fetch = () => Promise.reject(new Error('uit'));
    c.allergenList = [{ id: 9 }];
    await c._markAllergenFree([9]);
    await c.openAllergenPanel({ id: 1 });
    return uit;
  }, mislukt);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page, false);
  expect(t.simpel).toBe('Simpel');
  expect(t.samengesteld).toBe('Samengesteld');
  expect(t.rollen).toEqual(['Voorbereiding', 'Hoofddeeg', 'Afwerking', 'Basisdeeg']);
  expect(t.bevestig).toEqual(['Archiveren', 'Weet je zeker dat je “Desembrood” wilt archiveren?', 'Archiveren']);
  expect(t.toasts).toEqual([
    'Categorie gewijzigd',
    '“Desembrood (kopie)” aangemaakt',
    '“Desembrood” gearchiveerd',
    '1 ingredient als gecontroleerd allergeen-vrij gemarkeerd',
    '3 ingredienten als gecontroleerd allergeen-vrij gemarkeerd',
    'Markeren mislukt',
    'Kon de allergeen-status niet ophalen',
  ]);
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page, false);
  expect(t.simpel).toBe('Einfach');
  expect(t.samengesteld).toBe('Zusammengesetzt');
  expect(t.rollen).toEqual(['Vorbereitung', 'Hauptteig', 'Fertigstellung', 'Grundteig']);
  expect(t.bevestig).toEqual(['Archivieren', 'Möchtest du „Desembrood“ wirklich archivieren?', 'Archivieren']);
  expect(t.toasts).toEqual([
    'Kategorie geändert',
    '„Desembrood (kopie)“ angelegt',
    '„Desembrood“ archiviert',
    '1 Zutat als geprüft allergenfrei markiert',
    '3 Zutaten als geprüft allergenfrei markiert',
    'Markieren fehlgeschlagen',
    'Allergenstatus konnte nicht geladen werden',
  ]);
});

test('DE foutmeldingen bij een mislukte aanvraag', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page, true);
  expect(t.toasts.slice(0, 2)).toEqual(['Kategorie ändern fehlgeschlagen', 'Duplizieren fehlgeschlagen']);
  expect(t.toasts).toContain('Archivieren fehlgeschlagen');
});
