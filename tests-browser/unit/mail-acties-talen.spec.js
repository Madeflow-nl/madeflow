// Browser-unit-test voor mail-actions.js (opnieuw versturen, adres reactiveren) in de paginataal (BO04T063).

const { test, expect } = require('@playwright/test');

const DE = {
  'Mail opnieuw in de wachtrij gezet.': 'Die Mail wurde erneut in die Warteschlange gestellt.',
  'Mail opnieuw verstuurd.': 'Die Mail wurde erneut gesendet.',
  'Versturen mislukt: %(fout)s': 'Senden fehlgeschlagen: %(fout)s',
  'Versturen mislukt door een netwerkfout.': 'Senden aufgrund eines Netzwerkfehlers fehlgeschlagen.',
  'Factuur opnieuw verstuurd.': 'Die Rechnung wurde erneut gesendet.',
  'Adres gereactiveerd.': 'Adresse reaktiviert.',
  'Kon adres niet reactiveren: %(fout)s': 'Adresse konnte nicht reaktiviert werden: %(fout)s',
  'Onbekende fout. Probeer het later opnieuw.': 'Unbekannter Fehler. Versuche es später erneut.',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) {
      window.django = { gettext: (s) => catalogus[s] || s };
    }
    window.__toasts = [];
    window.showToast = (soort, tekst) => window.__toasts.push(tekst);
    window.__antwoorden = [];
    window.fetch = () => {
      const a = window.__antwoorden.shift();
      if (a === 'netwerk') return Promise.reject(new Error('netwerk'));
      return Promise.resolve({ ok: a.ok, status: a.ok ? 200 : 400, json: () => Promise.resolve(a.data) });
    };
    document.body.innerHTML =
      '<button id="m" data-action="resend-mail" data-order-id="1" data-email-type="x">Opnieuw</button>' +
      '<button id="i" data-action="resend-invoice" data-invoice-id="2">Factuur</button>' +
      '<div><span class="badge--danger"></span><button id="r" data-action="reactivate-email" data-customer-id="3">Reactiveer</button></div>';
  }, catalogus);
  await page.addScriptTag({ url: '/static/js/mail-actions.js' });
}

async function klik(page, id, antwoord) {
  await page.evaluate((antwoord) => window.__antwoorden.push(antwoord), antwoord);
  await page.evaluate((id) => document.getElementById(id) && document.getElementById(id).click(), id);
  await page.waitForTimeout(50);
}

async function alles(page) {
  await klik(page, 'm', { ok: true, data: { via: 'queue' } });
  await klik(page, 'm', { ok: true, data: {} });
  await klik(page, 'm', { ok: false, data: { detail: 'Niet toegestaan' } });
  await klik(page, 'm', { ok: false, data: null });
  await klik(page, 'm', 'netwerk');
  await klik(page, 'i', { ok: true, data: {} });
  await klik(page, 'r', { ok: true, data: {} });
  return page.evaluate(() => window.__toasts);
}

test('BO04T063 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  expect(await alles(page)).toEqual([
    'Mail opnieuw in de wachtrij gezet.',
    'Mail opnieuw verstuurd.',
    'Versturen mislukt: Niet toegestaan',
    'Versturen mislukt: Onbekende fout. Probeer het later opnieuw.',
    'Versturen mislukt door een netwerkfout.',
    'Factuur opnieuw verstuurd.',
    'Adres gereactiveerd.',
  ]);
});

test('BO04T063 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  expect(await alles(page)).toEqual([
    'Die Mail wurde erneut in die Warteschlange gestellt.',
    'Die Mail wurde erneut gesendet.',
    'Senden fehlgeschlagen: Niet toegestaan',
    'Senden fehlgeschlagen: Unbekannter Fehler. Versuche es später erneut.',
    'Senden aufgrund eines Netzwerkfehlers fehlgeschlagen.',
    'Die Rechnung wurde erneut gesendet.',
    'Adresse reaktiviert.',
  ]);
});
