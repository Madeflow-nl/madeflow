// Browser-unit-test voor recurring.js en recurring-list.js in de paginataal (BO04T091): bevestiging en meldingen.

const { test, expect } = require('@playwright/test');

const DE = {
  'Weet je zeker dat je deze herhaling wilt stoppen?': 'Bist du sicher, dass du diese Wiederholung beenden möchtest?',
  'Stoppen mislukt: %(fout)s': 'Beenden fehlgeschlagen: %(fout)s',
  'Weghalen mislukt: %(fout)s': 'Entfernen fehlgeschlagen: %(fout)s',
  'Weghalen mislukt: geen verbinding. Probeer het opnieuw.': 'Entfernen fehlgeschlagen: keine Verbindung. Versuche es erneut.',
  'De mail is verstuurd.': 'Die E-Mail wurde gesendet.',
};

async function boot(page, catalogus) {
  await page.goto('/');
  await page.evaluate((catalogus) => {
    if (catalogus) window.django = { gettext: (s) => catalogus[s] || s };
    window.__tekst = [];
    window.confirm = (t) => { window.__tekst.push(t); return true; };
    window.alert = (t) => { window.__tekst.push(t); };
  }, catalogus);
  for (const bron of ['webshop/recurring.js', 'recurring-wijzig.js', 'recurring-list.js']) {
    await page.addScriptTag({ url: '/static/js/' + bron });
  }
}

function teksten(page) {
  return page.evaluate(async () => {
    const wacht = () => new Promise((r) => setTimeout(r, 50));
    window.fetch = () => Promise.resolve({ ok: false, status: 400, text: () => Promise.resolve('{"detail":"nee"}') });
    const lijst = window.recurringOverview();
    lijst.confirmStop(1);
    await wacht();
    lijst.haalExtraWeg(1, 2, 'zeker?');
    await wacht();
    window.fetch = () => Promise.reject(new Error('offline'));
    lijst.haalExtraWeg(1, 2, 'zeker?');
    await wacht();
    window.fetch = () => Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    lijst.resendInvite(1);
    await wacht();
    return { tekst: window.__tekst, bericht: lijst.paymentPanel.message };
  });
}

test('BO04T091 NL zonder catalogus: teksten woordelijk gelijk', async ({ page }) => {
  await boot(page, null);
  const t = await teksten(page);
  expect(t.tekst).toEqual([
    'Weet je zeker dat je deze herhaling wilt stoppen?',
    'Stoppen mislukt: nee',
    'zeker?',
    'Weghalen mislukt: nee',
    'zeker?',
    'Weghalen mislukt: geen verbinding. Probeer het opnieuw.',
  ]);
  expect(t.bericht).toBe('De mail is verstuurd.');
});

test('BO04T091 DE: hele zinnen uit de catalogus', async ({ page }) => {
  await boot(page, DE);
  const t = await teksten(page);
  expect(t.tekst).toEqual([
    'Bist du sicher, dass du diese Wiederholung beenden möchtest?',
    'Beenden fehlgeschlagen: nee',
    'zeker?',
    'Entfernen fehlgeschlagen: nee',
    'zeker?',
    'Entfernen fehlgeschlagen: keine Verbindung. Versuche es erneut.',
  ]);
  expect(t.bericht).toBe('Die E-Mail wurde gesendet.');
});
