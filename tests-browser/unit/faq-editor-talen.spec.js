// Browser-unit-test voor de teksten in static/js/faq-editor.js (BO08T049, BO08T050).
//
// NL blijft woordelijk gelijk (ook zonder catalogus); een andere taal krijgt hele zinnen uit de catalogus.
// De vraag van de bakker komt er één keer in, ook als hij zelf iets als %(vraag)s bevat.

const { test, expect } = require('@playwright/test');

const DE = {
  'Vraag is verplicht.': 'Eine Frage ist erforderlich.',
  'Vraag verwijderen': 'Frage löschen',
  'Verwijderen': 'Löschen',
  'Weet je zeker dat je "%(vraag)s" wilt verwijderen?': 'Bist du sicher, dass du „%(vraag)s“ löschen möchtest?',
  'Kon FAQ items niet laden.': 'Die FAQ-Einträge konnten nicht geladen werden.',
};

async function boot(page, taal, catalogus, vraag) {
  await page.goto('/');
  await page.evaluate(([taal, catalogus]) => {
    document.documentElement.setAttribute('lang', taal);
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { data: (naam, fn) => { window.__component = fn; } };
  }, [taal, catalogus]);
  await page.addScriptTag({ url: '/static/js/faq-editor.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
  return page.evaluate(async (vraag) => {
    const c = window.__component();
    const uit = {};
    c.form = { question: '' };
    c._getEditorContent = () => '';
    await c.saveItem();
    uit.verplicht = c.errorMsg;
    let confirm = null;
    window.showConfirm = (opts) => { confirm = opts; };
    c.confirmDelete({ id: 1, question: vraag });
    uit.titel = confirm.title;
    uit.beschrijving = confirm.desc;
    uit.knop = confirm.confirmText;
    window.fetch = () => Promise.reject(new Error('offline'));
    await c.loadItems();
    uit.laden = c.errorMsg;
    return uit;
  }, vraag);
}

test('NL blijft woordelijk gelijk, ook zonder catalogus', async ({ page }) => {
  const t = await boot(page, 'nl', null, 'Wat kost brood?');
  expect(t.verplicht).toBe('Vraag is verplicht.');
  expect(t.titel).toBe('Vraag verwijderen');
  expect(t.beschrijving).toBe('Weet je zeker dat je "Wat kost brood?" wilt verwijderen?');
  expect(t.knop).toBe('Verwijderen');
  expect(t.laden).toBe('Kon FAQ items niet laden.');
});

test('DE krijgt hele zinnen uit de catalogus en de vraag komt er één keer in', async ({ page }) => {
  const t = await boot(page, 'de', DE, 'Kost %(vraag)s extra?');
  expect(t.verplicht).toBe('Eine Frage ist erforderlich.');
  expect(t.titel).toBe('Frage löschen');
  expect(t.beschrijving).toBe('Bist du sicher, dass du „Kost %(vraag)s extra?“ löschen möchtest?');
  expect(t.knop).toBe('Löschen');
  expect(t.laden).toBe('Die FAQ-Einträge konnten nicht geladen werden.');
});
