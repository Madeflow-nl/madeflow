// Browser-unit-test voor het zijpaneel van een bestelling in de paginataal (BO04T014):
// static/js/quickview.js. NL blijft woordelijk gelijk (ook zonder catalogus).

const { test, expect } = require('@playwright/test');

const DE = {
  'Bijgewerkt.': 'Aktualisiert.',
  'Dat lukte niet.': 'Das hat nicht geklappt.',
  'Klaar voor afhaal': 'Bereit zur Abholung',
  'Klaar voor verzending': 'Bereit zum Versand',
  'Weet je zeker dat je deze bestelling als klaar wilt markeren? De klant ontvangt een email.': 'Bist du sicher, dass du diese Bestellung als fertig markieren willst? Der Kunde erhält eine E-Mail.',
  'Ja, markeren': 'Ja, markieren',
  'Status bijgewerkt': 'Status aktualisiert',
  'Er ging iets mis': 'Etwas ist schiefgelaufen',
  'Verbinding mislukt': 'Verbindung fehlgeschlagen',
  'Kon order niet laden: %(fout)s': 'Bestellung konnte nicht geladen werden: %(fout)s',
  'Order #%(nummer)s': 'Bestellung #%(nummer)s',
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
    window.Alpine = { store(naam, winkel) { window.__q = winkel; } };
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/quickview.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function teksten(page) {
  return page.evaluate(async () => {
    const q = window.__q;
    q._confirmMarkReady(5, 'ready_pickup');
    q._confirmMarkReady(5, 'ready_shipping');
    const uit = { bevestigingen: window.__confirms.map((o) => [o.title, o.desc, o.confirmText]) };
    q._parseAndSetContent('<div class="quickview-header"><div><span class="badge-x">B</span></div></div>', 9);
    uit.titel = q.title;
    const antwoorden = [
      { success: true }, { success: false }, { success: true, message: '' },
    ];
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve(antwoorden.shift()) });
    q._loadOrder = () => {};
    q._postStatusUpdate(5, 'ready_pickup');
    await new Promise((r) => setTimeout(r, 30));
    q._postStatusUpdate(5, 'ready_pickup');
    await new Promise((r) => setTimeout(r, 30));
    const formulier = document.createElement('form');
    formulier.setAttribute('data-qv-ajax', '');
    formulier.action = '/x/';
    document.body.appendChild(formulier);
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve({ success: true }) });
    q.handlePanelSubmit({ target: formulier, defaultPrevented: false, preventDefault() {} });
    await new Promise((r) => setTimeout(r, 30));
    window.fetch = () => Promise.resolve({ json: () => Promise.resolve({ success: false }) });
    q.handlePanelSubmit({ target: formulier, defaultPrevented: false, preventDefault() {} });
    await new Promise((r) => setTimeout(r, 30));
    window.fetch = () => Promise.reject(new Error('uit'));
    q.handlePanelSubmit({ target: formulier, defaultPrevented: false, preventDefault() {} });
    await new Promise((r) => setTimeout(r, 30));
    uit.toasts = window.__toasts.map((t) => t[1]);
    return uit;
  });
}

test('BO04T014 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.bevestigingen).toEqual([
    ['Klaar voor afhaal', 'Weet je zeker dat je deze bestelling als klaar wilt markeren? De klant ontvangt een email.', 'Ja, markeren'],
    ['Klaar voor verzending', 'Weet je zeker dat je deze bestelling als verzonden wilt markeren? De klant ontvangt een email.', 'Ja, markeren'],
  ]);
  expect(t.titel).toBe('Order #9');
  expect(t.toasts).toEqual([
    'Status bijgewerkt',
    'Er ging iets mis',
    'Bijgewerkt.',
    'Dat lukte niet.',
    'Verbinding mislukt',
  ]);
});

test('BO04T014 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.bevestigingen[0]).toEqual([
    'Bereit zur Abholung',
    'Bist du sicher, dass du diese Bestellung als fertig markieren willst? Der Kunde erhält eine E-Mail.',
    'Ja, markieren',
  ]);
  expect(t.titel).toBe('Bestellung #9');
  expect(t.toasts).toEqual([
    'Status aktualisiert',
    'Etwas ist schiefgelaufen',
    'Aktualisiert.',
    'Das hat nicht geklappt.',
    'Verbindung fehlgeschlagen',
  ]);
});
