const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// QV-open baseline voor product-content. Klikt op de eerste product-rij
// in products-list, wacht tot de QV-overlay zichtbaar is met geladen content,
// screenshot fullPage.
//
// Klik-trigger volgens template:
//   templates/backoffice/products/list.html:163 (mobile: <div class="row">)
//   templates/backoffice/products/list.html:241 (desktop: <tr>)
test.describe('Products list QV open - visual baseline', () => {
  test('products QV open after row click', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/products/');
    await awaitPageReady(page);

    // Detecteer viewport om juiste klik-selector te kiezen.
    // Desktop: tbody tr:has(.p-cell) — sluit verborgen .cat-row (CATEGORY TABLE
    // in andere tab) uit, want die heeft geen .p-cell.
    // Mobile: .row — uniek op deze page.
    const viewport = page.viewportSize();
    const isMobile = viewport && viewport.width < 768;
    const rowSelector = isMobile ? '.row' : 'tbody tr:has(.p-cell)';

    await page.locator(rowSelector).first().click();

    // QV is een Alpine-store-driven overlay. Wacht tot zichtbaar én content
    // gerendered (qv-panel met body content).
    await page.waitForSelector('.qv-overlay.qv-open, .qv-overlay[class*="open"]', {
      state: 'visible',
      timeout: 5000,
    }).catch(async () => {
      // Fallback: sommige pages togglen qv-overlay zichtbaarheid via x-show ipv class
      await page.waitForSelector('.qv-overlay', { state: 'visible', timeout: 5000 });
    });

    // Extra stabilisatie voor lazy Alpine-rendering
    await page.waitForTimeout(400);

    await expect(page).toHaveScreenshot('products-qv-open.png', { fullPage: true });
  });
});
