const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// Order 59 is een geseed demo-order in demobakker-feature (4 lines, status=completed,
// customer 8 Demo Klant, pickup_location 3 Hoofdwinkel). Hardcoded voor stabiliteit;
// bij re-seed van demobakker moet dit ID mogelijk bijgewerkt worden.
test.describe('Order detail - visual baseline', () => {
  test('order detail page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/orders/59/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    await expect(page).toHaveScreenshot('order-detail.png', { fullPage: true });
  });
});
