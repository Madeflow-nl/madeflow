const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady, WEBSHOP_URL } = require('./fixture');

// Webshop home is anoniem - geen auth nodig. Storage state van backoffice
// is een ander subdomain, heeft geen effect hier. Clear cookies om zekerheid.
test.describe('Webshop home - visual baseline', () => {
  test('webshop home page', async ({ page, context }) => {
    await context.clearCookies();
    await stabilizePage(page);
    await page.goto(WEBSHOP_URL + '/');
    await awaitPageReady(page);

    await expect(page).toHaveScreenshot('shop-home.png', { fullPage: true });
  });
});
