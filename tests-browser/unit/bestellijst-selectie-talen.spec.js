// Browser-unit-test voor de selectie en bulkacties van de bestellijst in de paginataal (BO04T007):
// static/js/orders-list-selection.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const DE = {
  'Klaar melden': 'Als fertig melden',
  'Ja, klaar melden': 'Ja, als fertig melden',
  '%(aantal)s bestelling(en) als klaar markeren? Klanten ontvangen een bevestigingsmail.': '%(aantal)s Bestellung(en) als fertig markieren? Kunden erhalten eine Bestätigungs-E-Mail.',
  '%(aantal)s bestelling(en) per post worden gemeld als ingepakt; %(mail)s daarvan krijgen de ingepakt-mail.': '%(aantal)s Bestellung(en) per Post werden als verpackt gemeldet; %(mail)s davon erhalten die Verpackt-Mail.',
  '%(aantal)s bestelling(en) op klaar gezet': '%(aantal)s Bestellung(en) auf fertig gesetzt',
  '%(aantal)s mail(s) verstuurd': '%(aantal)s E-Mail(s) versendet',
  '%(aantal)s order(s) konden niet worden bijgewerkt': '%(aantal)s Bestellung(en) konnten nicht aktualisiert werden',
  'Verbinding mislukt': 'Verbindung fehlgeschlagen',
  'Voltooien': 'Abschließen',
  '%(aantal)s bestelling(en) als afgerond markeren?': '%(aantal)s Bestellung(en) als abgeschlossen markieren?',
  'Bestelling als verzonden markeren?': 'Bestellung als versendet markieren?',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.__confirms = [];
    window.showToast = (soort, tekst) => window.__toasts.push([soort, tekst]);
    window.showConfirm = (opties) => window.__confirms.push(opties);
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/orders-list-selection.js' });
}

function teksten(page) {
  return page.evaluate(async () => {
    const c = Object.assign({
      selectedIds: [1, 2, 3],
      items: [
        { id: 1, status: 'processing', is_post: false },
        { id: 2, status: 'processing', is_post: true, verzend: { acties: ['ingepakt'], ingepakt_mail: true } },
        { id: 3, status: 'ready_shipping', is_post: false },
      ],
      bulkLoading: false,
      fetchItems() {},
      _getCsrfToken: () => 't',
    }, window.ordersListSelection);
    const uit = {};
    window.fetch = () => Promise.resolve({
      json: () => Promise.resolve({ updated: 2, emails_sent: 1, errors: [1] }),
    });
    c.bulkKlaar();
    uit.klaar = { ...window.__confirms[0] };
    window.__confirms[0].onConfirm();
    await new Promise((r) => setTimeout(r, 50));
    c.selectedIds = [1, 2, 3];
    c.bulkVoltooien();
    uit.voltooien = { title: window.__confirms[1].title, desc: window.__confirms[1].desc };
    c.singleVerzenden(3);
    uit.enkel = window.__confirms[2].desc;
    window.fetch = () => Promise.reject(new Error('uit'));
    c.bulkLoading = false;
    c._callBulkStatus([1], 'klaar', 'x');
    await new Promise((r) => setTimeout(r, 50));
    uit.toasts = window.__toasts.map((t) => t[1]);
    delete uit.klaar.onConfirm;
    return uit;
  });
}

test('BO04T007 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.klaar).toEqual({
    title: 'Klaar melden',
    desc: '2 bestelling(en) als klaar markeren? Klanten ontvangen een bevestigingsmail. 1 bestelling(en) per post worden gemeld als ingepakt; 1 daarvan krijgen de ingepakt-mail.',
    confirmText: 'Ja, klaar melden',
  });
  expect(t.voltooien).toEqual({ title: 'Voltooien', desc: '3 bestelling(en) als afgerond markeren?' });
  expect(t.enkel).toBe('Bestelling als verzonden markeren?');
  expect(t.toasts).toEqual([
    '2 bestelling(en) op klaar gezet — 1 mail(s) verstuurd',
    '1 order(s) konden niet worden bijgewerkt',
    'Verbinding mislukt',
  ]);
});

test('BO04T007 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.klaar.title).toBe('Als fertig melden');
  expect(t.klaar.confirmText).toBe('Ja, als fertig melden');
  expect(t.klaar.desc).toBe('2 Bestellung(en) als fertig markieren? Kunden erhalten eine Bestätigungs-E-Mail. 1 Bestellung(en) per Post werden als verpackt gemeldet; 1 davon erhalten die Verpackt-Mail.');
  expect(t.voltooien).toEqual({ title: 'Abschließen', desc: '3 Bestellung(en) als abgeschlossen markieren?' });
  expect(t.enkel).toBe('Bestellung als versendet markieren?');
  expect(t.toasts).toEqual([
    '2 Bestellung(en) auf fertig gesetzt — 1 E-Mail(s) versendet',
    '1 Bestellung(en) konnten nicht aktualisiert werden',
    'Verbindung fehlgeschlagen',
  ]);
});
