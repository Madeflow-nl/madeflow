const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// Product 279 is een actief product in demobakker-feature (Broodje van De Wilg,
// vat=Laag 9%). Hardcoded voor stabiliteit; bij re-seed mogelijk bijwerken.
test.describe('Products form - visual baseline', () => {
  test('product edit page', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/products/279/bewerken/');
    await awaitPageReady(page);

    await expect(page.locator('h1, .page-title').first()).toBeVisible();

    // Wacht tot Alpine de productForm-state geladen heeft (anders pakt schot een blank
    // formulier voor data binding is gedaan).
    await page.waitForFunction(() => {
      const el = document.querySelector('[x-data="productForm()"]');
      return el && el.__x && el.__x.$data && el.__x.$data.product && el.__x.$data.product.name;
    }, { timeout: 5000 }).catch(() => {});

    await expect(page).toHaveScreenshot('products-form.png', { fullPage: true });
  });
});
