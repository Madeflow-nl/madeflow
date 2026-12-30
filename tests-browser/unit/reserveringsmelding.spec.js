// Browser-unit-test voor de kassamelding van reserveer direct.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/reserveringsmelding.spec.js

const { test, expect } = require('@playwright/test');

function melding(id, extra) {
  return Object.assign({
    id: id, soort: 'betaald', naam: 'Test Klant', telefoon: '0612345678',
    regels: [{ aantal: 1, naam: 'Zondagsbrood' }], bedrag: '5.50', ophalen_voor: '17:00',
    ordernummer: 'T-1',
  }, extra || {});
}

async function laad(page, meldingen) {
  await page.goto('/');
  await page.evaluate((lijst) => {
    document.body.innerHTML = '<div id="reservering-melding" class="rm-overlay" hidden ' +
      'data-url="/meldingen" data-gezien-url="/gezien"></div>';
    window.__posts = [];
    window.__meldingen = lijst;
    window.fetch = (url, opties) => {
      if (opties && opties.method === 'POST') {
        const id = JSON.parse(opties.body).reservering_id;
        window.__posts.push(id);
        window.__meldingen = window.__meldingen.filter((m) => m.id !== id);
        return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({}) });
      }
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ meldingen: window.__meldingen }) });
    };
  }, meldingen);
  await page.addStyleTag({ url: '/static/css/kassa/reserveringsmelding.css' });
  await page.addScriptTag({ url: '/static/js/kassa/reserveringsmelding.js' });
  await page.waitForTimeout(100);
}

test('geen meldingen: niets op het scherm', async ({ page }) => {
  await laad(page, []);
  expect(await page.evaluate(() => document.getElementById('reservering-melding').hidden)).toBe(true);
});

test('betaalde reservering: venster met naam, brood en Gezien', async ({ page }) => {
  await laad(page, [melding(7)]);
  await expect(page.getByRole('alertdialog')).toBeVisible();
  await expect(page.locator('.rm-titel')).toHaveText('Leg apart voor Test Klant');
  await expect(page.locator('.rm-regel')).toHaveText('1 × Zondagsbrood');
  await expect(page.locator('.rm-info')).toContainText('vóór 17:00');
  await expect(page.getByRole('button', { name: 'Gezien, ligt apart' })).toBeFocused();
});

test('Escape sluit niet, Gezien wel en meldt het aan de server', async ({ page }) => {
  await laad(page, [melding(7)]);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('alertdialog')).toBeVisible();
  await page.getByRole('button', { name: 'Gezien, ligt apart' }).click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  expect(await page.evaluate(() => window.__posts)).toEqual([7]);
});

test('twee meldingen op volgorde met teller', async ({ page }) => {
  await laad(page, [melding(7), melding(8, { naam: 'Tweede Klant' })]);
  await expect(page.locator('.rm-label')).toContainText('1 van 2');
  await page.getByRole('button', { name: 'Gezien, ligt apart' }).click();
  await expect(page.locator('.rm-titel')).toHaveText('Leg apart voor Tweede Klant');
});

test('betaald maar op: andere tekst en gewoon Gezien', async ({ page }) => {
  await laad(page, [melding(9, { soort: 'op' })]);
  await expect(page.locator('.rm-label')).toContainText('BETAALD MAAR OP');
  await expect(page.locator('.rm-info')).toContainText('gaat automatisch terug');
  await expect(page.getByRole('button', { name: 'Gezien', exact: true })).toBeVisible();
});

test('een naam met opmaaktekens blijft tekst', async ({ page }) => {
  await laad(page, [melding(7, { naam: '<b>Klant</b>' })]);
  await expect(page.locator('.rm-titel')).toHaveText('Leg apart voor <b>Klant</b>');
  expect(await page.locator('.rm-titel b').count()).toBe(0);
});
