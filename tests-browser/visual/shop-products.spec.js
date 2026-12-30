const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady, WEBSHOP_URL } = require('./fixture');

test.describe('Webshop products - visual baseline', () => {
  test('webshop assortiment page', async ({ page, context }) => {
    await context.clearCookies();
    await stabilizePage(page);
    await page.goto(WEBSHOP_URL + '/assortiment/');
    await awaitPageReady(page);

    await expect(page).toHaveScreenshot('shop-products.png', { fullPage: true });
  });
});
