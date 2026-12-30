// Browser-unit-test voor het bestellijst-script in de paginataal (BO04T006):
// static/js/orders-list.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// paginataal krijgt hele zinnen uit de catalogus.

const { test, expect } = require('@playwright/test');

const DE = {
  'Klant': 'Kunde',
  'Zonder datum': 'Ohne Datum',
  'Fout bij laden van orders.': 'Fehler beim Laden der Bestellungen.',
  '%(aantal)s totaal': '%(aantal)s insgesamt',
  '%(geladen)s van %(totaal)s geladen': '%(geladen)s von %(totaal)s geladen',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push([soort, tekst]);
    window.loadWeetje = () => Promise.resolve(null);
    window.createListController = (opties) => ({ tabs: opties.tabs, items: [], totalCount: 0, search: '', sort: { key: 'pickup_date', order: 'desc' } });
    window.Alpine = { data(naam, fabriek) { window.__c = fabriek(); } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/orders-list.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const c = window.__c;
    c.items = [{ id: 1, pickup_date: null }, { id: 2, pickup_date: '2026-11-17', pickup_date_display: 'di 17 nov' }];
    c.totalCount = 7;
    c._formatDate = () => '2026-11-17';
    c.selectedIds = [];
    const uit = {
      sorteer: c.sortOptions.map((o) => o.label),
      totaal: c.totalCountLabel(),
      geladen: c.loadedCountLabel(),
      groepen: c.dayGroups().map((g) => g.label),
    };
    window.fetch = () => Promise.reject(new Error('uit'));
    c.search = '';
    c.statusOn = [];
    c.locationOn = [];
    c.fetchItems(false);
    await new Promise((r) => setTimeout(r, 50));
    uit.toasts = window.__toasts.map((t) => t[1]);
    return uit;
  });
}

test('BO04T006 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.sorteer).toEqual(['Datum', 'Klant', 'Status']);
  expect(t.totaal).toBe('7 totaal');
  expect(t.geladen).toBe('2 van 7 geladen');
  expect(t.groepen).toEqual(['di 17 nov', 'Zonder datum']);
  expect(t.toasts).toEqual(['Fout bij laden van orders.']);
});

test('BO04T006 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.sorteer).toEqual(['Datum', 'Kunde', 'Status']);
  expect(t.totaal).toBe('7 insgesamt');
  expect(t.geladen).toBe('2 von 7 geladen');
  expect(t.groepen).toEqual(['di 17 nov', 'Ohne Datum']);
  expect(t.toasts).toEqual(['Fehler beim Laden der Bestellungen.']);
});
