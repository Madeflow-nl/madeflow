// Browser-unit-test voor het detailscript van een bestelling in de paginataal (BO04T049, BO04T050):

const { test, expect } = require('@playwright/test');

const DE = {
  'Sla eerst je wijzigingen op. Daarna kun je de status wijzigen.': 'Speichere zuerst deine Änderungen. Danach kannst du den Status ändern.',
  'Aantal moet minimaal 1 zijn': 'Anzahl muss mindestens 1 sein',
  'Regel verwijderen?': 'Position entfernen?',
  'Weet je zeker dat je deze regel wilt verwijderen?': 'Möchtest du diese Position wirklich entfernen?',
  'Ja, verwijderen': 'Ja, entfernen',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.__confirms = [];
    window.showToast = (soort, tekst) => window.__toasts.push(tekst);
    window.showConfirm = (opties) => window.__confirms.push(opties);
    window.Alpine = { data(naam, fabriek) { window.__od = fabriek(); } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/order-detail.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(() => {
    const o = window.__od;
    o.hasUnsavedChanges = true;
    o.blockIfUnsaved({ preventDefault() {} });
    o.orderLines = [{ id: 1, quantity: 0, unitPriceIncl: '5.00' }];
    o.orderId = 7;
    o._doSaveLines(false, false);
    o.deleteLine(1);
    return {
      toasts: window.__toasts,
      bevestiging: [window.__confirms[0].title, window.__confirms[0].desc, window.__confirms[0].confirmText],
    };
  });
}

test('BO04T049 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.toasts).toEqual([
    'Sla eerst je wijzigingen op. Daarna kun je de status wijzigen.',
    'Aantal moet minimaal 1 zijn',
  ]);
  expect(t.bevestiging).toEqual(['Regel verwijderen?', 'Weet je zeker dat je deze regel wilt verwijderen?', 'Ja, verwijderen']);
});

test('BO04T049 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.toasts).toEqual([
    'Speichere zuerst deine Änderungen. Danach kannst du den Status ändern.',
    'Anzahl muss mindestens 1 sein',
  ]);
  expect(t.bevestiging).toEqual(['Position entfernen?', 'Möchtest du diese Position wirklich entfernen?', 'Ja, entfernen']);
});
