const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// QV-open baseline voor customer-content. Klikt eerste customer-rij,
// wacht tot QV-overlay zichtbaar, screenshot fullPage.
//
// Klik-trigger volgens template:
//   templates/customers/customer_list.html:136 (mobile: <div class="row">)
//   templates/customers/customer_list.html:227 (desktop: <tr> in <tbody>)
test.describe('Customers list QV open - visual baseline', () => {
  test('customer QV open after row click', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/customers/');
    await awaitPageReady(page);

    const viewport = page.viewportSize();
    const isMobile = viewport && viewport.width < 768;
    const rowSelector = isMobile ? '.row' : 'tbody tr';

    await page.locator(rowSelector).first().click();

    await page.waitForSelector('.qv-overlay', { state: 'visible', timeout: 5000 });
    await page.waitForTimeout(400);

    await expect(page).toHaveScreenshot('customers-qv-open.png', { fullPage: true });
  });
});
