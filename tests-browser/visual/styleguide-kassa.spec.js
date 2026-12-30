const { test, expect } = require('@playwright/test');
const { stabilizePage, awaitPageReady } = require('./fixture');

// Pixel-kanarie op de levende styleguide-kassa (/styleguide/kassa/), inclusief de
// 2px accent-rand om de QR. Bewaakt onbedoelde styling-drift: elke visuele
// wijziging > maxDiffPixelRatio maakt deze test rood met een diff-beeld.
//
// SPELREGEL bij een rode kanarie:
//   - Onbedoeld? De drift is een bug; fix de CSS, niet de baseline.
//   - Bedoeld? Update de baseline (`npm run test:visual:update`, alleen deze spec),
//     leg een voor/na-beeld voor en haal het smaak-akkoord van de eigenaar. NOOIT de test
//     omzeilen of maxDiffPixelRatio verruimen om het verschil te verbergen.
//
// Auth: superuser-sessie (auth.superuser.setup.js / feature-user) - de pagina is
// superuser-only.
test.describe('Styleguide kassa - visual baseline', () => {
  test('styleguide kassa', async ({ page }) => {
    await stabilizePage(page);
    await page.goto('/styleguide/kassa/');
    await awaitPageReady(page);
    await expect(page.locator('.sgd-face-head h1').first()).toBeVisible();
    await expect(page).toHaveScreenshot('styleguide-kassa.png', { fullPage: true });
  });
});
