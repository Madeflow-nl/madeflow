// Browser-unit-test: verlopen kassasessie -> pin-scherm (static/js/kassa/sessie.js).
//
// Korenschoof, 21 nov 2026: de sessie was op de server verlopen, elk verzoek kreeg de inlogpagina
// terug en het kassascherm bleef staan met een lege productlijst en "Netwerkfout".

const { test, expect } = require('@playwright/test');

async function laad(page, antwoord) {
  await page.goto('/');
  await page.evaluate((a) => {
    window.__antwoord = a;
    window.fetch = function () { return Promise.resolve(window.__antwoord); };
  }, antwoord);
  await page.addScriptTag({ url: '/static/js/kassa/sessie.js' });
}

test('doorverwijzing naar de login stuurt de kassa naar het pin-scherm', async ({ page }) => {
  await laad(page, { redirected: true, url: 'http://127.0.0.1:8123/pin/unlock/', type: 'basic' });
  const weg = await page.evaluate(() => window.kassaSessie.sessieWeg(window.__antwoord));
  expect(weg).toBe(true);
  await Promise.all([
    page.waitForURL('**/pin/unlock/'),
    page.evaluate(() => { window.fetch('/orders/api/picker-products/'); }),
  ]);
});

test('handmatige doorverwijzing van de offline-wachtrij telt ook', async ({ page }) => {
  await laad(page, { redirected: false, url: '', type: 'opaqueredirect' });
  await Promise.all([
    page.waitForURL('**/pin/unlock/'),
    page.evaluate(() => { window.fetch('/api/checkout/', { method: 'POST', redirect: 'manual' }); }),
  ]);
});

test('gewoon antwoord en andere doorverwijzing laten de kassa staan', async ({ page }) => {
  await laad(page, { redirected: false, url: 'http://127.0.0.1:8123/api/floor/', type: 'basic', ok: true });
  const uit = await page.evaluate(async () => {
    var r = await window.fetch('/api/floor/');
    var anders = { redirected: true, url: location.origin + '/orders/', type: 'basic' };
    return { ok: r.ok, anders: window.kassaSessie.sessieWeg(anders), pad: location.pathname };
  });
  expect(uit).toEqual({ ok: true, anders: false, pad: '/' });
});

test('antwoord van een andere server wordt niet beoordeeld', async ({ page }) => {
  await laad(page, { redirected: true, url: 'https://elders.example/login/', type: 'basic' });
  const pad = await page.evaluate(async () => {
    await window.fetch('https://elders.example/iets');
    return location.pathname;
  });
  expect(pad).toBe('/');
});
