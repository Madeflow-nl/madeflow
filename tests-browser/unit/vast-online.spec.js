// Browser-unit-test voor 'Toch verkopen?' aan de toonbank (reserveer direct).
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/vast-online.spec.js

const { test, expect } = require('@playwright/test');

async function laad(page) {
  await page.goto('/');
  await page.evaluate(() => { document.body.innerHTML = ''; window.__toegevoegd = 0; });
  await page.addStyleTag({ url: '/static/css/kassa/reserveringsmelding.css' });
  await page.addScriptTag({ url: '/static/js/kassa/vast_online.js' });
}

function voegToe(page, vastOnline, inMandje) {
  return page.evaluate(({ vast, mandje }) => {
    window.kassaVastOnline(
      { qty: 1, product: { name: 'Zondagsbrood', vast_online: vast } },
      mandje,
      () => { window.__toegevoegd += 1; }
    );
  }, { vast: vastOnline, mandje: inMandje });
}

test('zonder vastlegging: meteen toegevoegd', async ({ page }) => {
  await laad(page);
  await voegToe(page, null, 0);
  expect(await page.evaluate(() => window.__toegevoegd)).toBe(1);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
});

test('er is nog vrij brood naast de vastlegging: meteen toegevoegd', async ({ page }) => {
  await laad(page);
  await voegToe(page, { aantal: 1, minuten: 4, vrij: 1 }, 0);
  expect(await page.evaluate(() => window.__toegevoegd)).toBe(1);
});

test('laatste vrije al in het mandje: eerst vragen, Nee voegt niets toe', async ({ page }) => {
  await laad(page);
  await voegToe(page, { aantal: 1, minuten: 4, vrij: 1 }, 1);
  await expect(page.getByRole('alertdialog')).toContainText('nog 4 min');
  await page.getByRole('button', { name: 'Nee' }).click();
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  expect(await page.evaluate(() => window.__toegevoegd)).toBe(0);
});

test('Toch verkopen voegt het wel toe', async ({ page }) => {
  await laad(page);
  await voegToe(page, { aantal: 1, minuten: 2, vrij: 0 }, 0);
  await page.getByRole('button', { name: 'Toch verkopen' }).click();
  expect(await page.evaluate(() => window.__toegevoegd)).toBe(1);
});
