// Browser-unit-test voor de uitleg bij het eerste product in het vaste mandje
// (static/js/webshop/mandje-uitleg.js, docs/features/winkelweergave.md).

const { test, expect } = require('@playwright/test');

async function laad(page, mand) {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/');
  await page.evaluate((m) => {
    localStorage.setItem('cart', JSON.stringify(m));
    sessionStorage.clear();
    document.head.insertAdjacentHTML('beforeend', '<style>.winkel-uitleg{position:fixed;max-width:280px}</style>');
    document.body.innerHTML = '<aside class="cart-sidebar"><div class="sidebar-card" style="position:absolute;left:900px;top:100px;width:300px;height:200px"></div></aside>';
  }, mand);
  await page.addScriptTag({ url: '/static/js/webshop/winkel-mandje.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-uitleg.js' });
}

async function voegToe(page, aantal) {
  await page.evaluate((n) => {
    localStorage.setItem('cart', JSON.stringify([{ product_id: 1, quantity: n }]));
    window.dispatchEvent(new CustomEvent('cart-updated'));
  }, aantal);
  await page.waitForTimeout(350);
}

test('besluit: alleen 0 naar 1 en niet eerder gezien geeft uitleg', async ({ page }) => {
  await laad(page, []);
  const uit = await page.evaluate(() => {
    const b = window.MandjeUitleg.besluit;
    return [b(0, 1, false), b(0, 1, true), b(1, 2, false), b(2, 1, false), b(0, 0, false)];
  });
  expect(uit).toEqual(['uitleg', 'flits', 'flits', '', '']);
});

test('eerste product: wolk links van het mandje, één keer per bezoek', async ({ page }) => {
  await laad(page, []);
  await voegToe(page, 1);
  const wolk = page.locator('.winkel-uitleg');
  await expect(wolk).toHaveCount(1);
  await expect(wolk).toHaveAttribute('role', 'status');
  const pos = await page.evaluate(() => {
    const w = document.querySelector('.winkel-uitleg').getBoundingClientRect();
    return w.right <= 900;
  });
  expect(pos).toBe(true);
  await page.click('.winkel-uitleg button');
  await expect(wolk).toHaveCount(0);
  await voegToe(page, 0);
  await voegToe(page, 1);
  await expect(wolk).toHaveCount(0);
  expect(await page.evaluate(() => document.querySelector('.sidebar-card').classList.contains('winkel-flits'))).toBe(true);
});

test('herladen met inhoud: geen uitleg, wel oplichten bij meer', async ({ page }) => {
  await laad(page, [{ product_id: 1, quantity: 1 }]);
  await voegToe(page, 2);
  await expect(page.locator('.winkel-uitleg')).toHaveCount(0);
  expect(await page.evaluate(() => document.querySelector('.sidebar-card').classList.contains('winkel-flits'))).toBe(true);
});

test('een toets sluit de wolk; op de telefoon geen wolk', async ({ page }) => {
  await laad(page, []);
  await voegToe(page, 1);
  await page.waitForTimeout(80);
  await page.keyboard.press('Tab');
  await expect(page.locator('.winkel-uitleg')).toHaveCount(0);
  await laad(page, []);
  await page.setViewportSize({ width: 390, height: 800 });
  await voegToe(page, 1);
  await expect(page.locator('.winkel-uitleg')).toHaveCount(0);
});
