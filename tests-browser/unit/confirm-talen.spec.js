// Browser-unit-test voor de standaardteksten van het bevestigingsvenster in de paginataal (BO01T016):
// static/js/confirm.js. NL blijft woordelijk gelijk (ook zonder catalogus); eigen teksten van de
// aanroeper winnen altijd.

const { test, expect } = require('@playwright/test');

async function venster(page, catalogus, opts) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.Alpine = { store(naam, waarde) { window.__store = waarde; } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/confirm.js' });
  return page.evaluate((opts) => {
    document.dispatchEvent(new Event('alpine:init'));
    const s = window.__store;
    const voor = { confirmText: s.confirmText, cancelText: s.cancelText };
    s.show(Object.assign({}, opts, opts.zonderTitel ? { onConfirm: () => {} } : {}));
    return { voor, title: s.title, confirmText: s.confirmText, cancelText: s.cancelText };
  }, opts);
}

const FR = { 'Bevestigen': 'Confirmer', 'Annuleren': 'Annuler', 'Weet je het zeker?': 'Êtes-vous sûr ?' };

test('BO01T016 NL zonder catalogus: standaardteksten woordelijk gelijk', async ({ page }) => {
  const uit = await venster(page, null, { zonderTitel: true });
  expect(uit).toEqual({
    voor: { confirmText: 'Bevestigen', cancelText: 'Annuleren' },
    title: 'Weet je het zeker?', confirmText: 'Bevestigen', cancelText: 'Annuleren',
  });
});

test('BO01T016 FR: standaardteksten uit de catalogus', async ({ page }) => {
  const uit = await venster(page, FR, { zonderTitel: true });
  expect(uit.voor).toEqual({ confirmText: 'Confirmer', cancelText: 'Annuler' });
  expect(uit.title).toBe('Êtes-vous sûr ?');
  expect(uit.confirmText).toBe('Confirmer');
  expect(uit.cancelText).toBe('Annuler');
});

test('BO01T016 FR: teksten van de aanroeper blijven ongewijzigd', async ({ page }) => {
  const uit = await venster(page, FR, { title: 'Order verwijderen?', confirmText: 'Verwijderen', cancelText: 'Terug' });
  expect(uit.title).toBe('Order verwijderen?');
  expect(uit.confirmText).toBe('Verwijderen');
  expect(uit.cancelText).toBe('Terug');
});
