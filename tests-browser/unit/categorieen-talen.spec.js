// Browser-unit-test voor static/js/category-manager.js in de paginataal (BO07T027).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de
// catalogus. Categorienamen zijn eigen inhoud en blijven staan.

const { test, expect } = require('@playwright/test');

const DE = {
  '%(nummer)s van %(totaal)s': '%(nummer)s von %(totaal)s',
  'Categorieën laden mislukt': 'Kategorien konnten nicht geladen werden',
  'Opslaan mislukt': 'Speichern fehlgeschlagen',
  'Categorie laden mislukt': 'Kategorie konnte nicht geladen werden',
  'Categorienaam is verplicht': 'Der Kategoriename ist erforderlich',
  'Categorie aangemaakt': 'Kategorie angelegt',
  'Categorie opgeslagen': 'Kategorie gespeichert',
  'Kan niet verwijderen': 'Löschen nicht möglich',
  'Deze categorie is gekoppeld aan %(aantal)s actief(ve) recept(en). Ontkoppel eerst de recepten.':
    'Diese Kategorie ist mit %(aantal)s aktive(n) Rezept(en) verknüpft. Löse zuerst die Verknüpfung der Rezepte.',
  Begrepen: 'Verstanden',
  'Categorie verwijderen': 'Kategorie löschen',
  'Weet je zeker dat je “%(naam)s” wilt verwijderen?': 'Möchtest du „%(naam)s“ wirklich löschen?',
  Verwijderen: 'Löschen',
  'Categorie verwijderd': 'Kategorie gelöscht',
  'Verwijderen mislukt': 'Löschen fehlgeschlagen',
};

async function boot(page, taal, catalogus) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.loadWeetje = () => Promise.resolve(null);
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/category-manager.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const c = window.categoryManager();
    const uit = { toasts: [], bevestig: [] };
    window.showToast = (soort, t) => uit.toasts.push(t);
    window.showConfirm = (o) => {
      uit.bevestig.push([o.title, o.desc, o.confirmText]);
      if (o.onConfirm) o.onConfirm();
    };
    c._csrf = () => 'x';
    const wacht = () => new Promise((r) => setTimeout(r, 20));
    const antwoord = (status, waarde) => () => Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve(waarde) });
    c.categories = [{ id: 1, name: 'Brood' }, { id: 2, name: 'Gebak' }, { id: 3, name: 'Koek' }];
    c.qvIndex = 1;
    uit.teller = c.qvCounter;
    c.openCreateMode();
    c.saveCategory();
    window.fetch = antwoord(201, { id: 9, name: 'Taart', color: '#fff', display_order: 0 });
    c.createForm = { name: 'Taart', color: '#fff', display_order: 0 };
    c.openQuickView = () => {};
    c.saveCategory();
    await wacht();
    c.qvMode = 'edit';
    c.qvData = { id: 9, name: 'Taart', color: '#fff', display_order: 0 };
    window.fetch = antwoord(200, { id: 9, name: 'Taart', color: '#fff', display_order: 0 });
    c.saveCategory();
    await wacht();
    window.fetch = () => Promise.reject(new Error(''));
    c.qvMode = 'edit';
    c.saveCategory();
    await wacht();
    c.qvData = { id: 1, name: 'Brood', recipes: [{ id: 5 }, { id: 6 }] };
    c.deleteCategory();
    window.fetch = antwoord(200, { ok: true });
    c.qvData = { id: 1, name: 'Brood', recipes: [] };
    c.deleteCategory();
    await wacht();
    window.fetch = antwoord(500, {});
    c.qvData = { id: 1, name: 'Brood', recipes: [] };
    c.deleteCategory();
    await wacht();
    window.fetch = () => Promise.reject(new Error(''));
    c.loadCategories();
    await wacht();
    c.categories = [{ id: 1, name: 'Brood' }];
    c.openQuickView = window.categoryManager().openQuickView;
    c.qvData = null;
    c.openQuickView(1);
    await wacht();
    return uit;
  });
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  await boot(page, 'nl', null);
  const t = await teksten(page);
  expect(t.teller).toBe('2 van 3');
  expect(t.bevestig).toEqual([
    ['Kan niet verwijderen', 'Deze categorie is gekoppeld aan 2 actief(ve) recept(en). Ontkoppel eerst de recepten.', 'Begrepen'],
    ['Categorie verwijderen', 'Weet je zeker dat je “Brood” wilt verwijderen?', 'Verwijderen'],
    ['Categorie verwijderen', 'Weet je zeker dat je “Brood” wilt verwijderen?', 'Verwijderen'],
  ]);
  expect(t.toasts).toEqual([
    'Categorienaam is verplicht',
    'Categorie aangemaakt',
    'Categorie opgeslagen',
    'Opslaan mislukt',
    'Categorie verwijderd',
    'Verwijderen mislukt',
    'Categorieën laden mislukt',
    'Categorie laden mislukt',
  ]);
});

test('DE krijgt hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, 'de', DE);
  const t = await teksten(page);
  expect(t.teller).toBe('2 von 3');
  expect(t.bevestig).toEqual([
    ['Löschen nicht möglich', 'Diese Kategorie ist mit 2 aktive(n) Rezept(en) verknüpft. Löse zuerst die Verknüpfung der Rezepte.', 'Verstanden'],
    ['Kategorie löschen', 'Möchtest du „Brood“ wirklich löschen?', 'Löschen'],
    ['Kategorie löschen', 'Möchtest du „Brood“ wirklich löschen?', 'Löschen'],
  ]);
  expect(t.toasts).toEqual([
    'Der Kategoriename ist erforderlich',
    'Kategorie angelegt',
    'Kategorie gespeichert',
    'Speichern fehlgeschlagen',
    'Kategorie gelöscht',
    'Löschen fehlgeschlagen',
    'Kategorien konnten nicht geladen werden',
    'Kategorie konnte nicht geladen werden',
  ]);
});
