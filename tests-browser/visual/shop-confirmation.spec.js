const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady, WEBSHOP_URL } = require('./fixture');

// Order 59 tracking_token is hardcoded voor stabiliteit. Bij re-seed van
// demobakker-feature moet de token mogelijk bijgewerkt worden.
const TRACKING_TOKEN = '6d074b8d-8b6e-4cda-a8e6-e8411594c112';

test.describe('Webshop confirmation - visual baseline', () => {
  test('order confirmation page', async ({ page, context }) => {
    await context.clearCookies();
    await stabilizePage(page);
    await page.goto(WEBSHOP_URL + '/bevestiging/' + TRACKING_TOKEN + '/');
    await awaitPageReady(page);

    await expect(page).toHaveScreenshot('shop-confirmation.png', { fullPage: true });
  });
});
