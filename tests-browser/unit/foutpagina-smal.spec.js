// Browser-unit-test: de 404-pagina past op een smalle telefoon.
// .error-content is een flex-item van .error-page; zonder min-width: 0 hield het
// productraster het blok op vier kolommen van 180 px (768 px), ook op 320 en 375 px.
// Echte CSS in de volgorde van base.html; desktop blijft vier kolommen.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/foutpagina-smal.spec.js

const { test, expect } = require('@playwright/test');

const CSS = ['webshop/css/style.css', 'webshop/css/components/_detail-panel.css',
  'webshop/css/components/_cookie-banner.css', 'webshop/css/components/_whatsapp-fab.css',
  'css/webshop/bloemkiezer.css', 'webshop/css/components/_footer.css', 'webshop/css/components/_cart-sidebar.css',
  'webshop/css/components/_scroll-chevron.css', 'webshop/css/components/_add-product-modal.css',
  'webshop/css/components/_gift-cart.css', 'webshop/css/pages/_print.css', 'webshop/css/pages/_checkout.css',
  'webshop/css/components/_calendar-extra.css', 'webshop/css/pages/_status.css',
  'webshop/css/pages/_order-landing.css', 'webshop/css/pages/_home.css', 'webshop/css/pages/_static.css',
  'webshop/css/components/_shop-theme.css', 'webshop/css/pages/_winkel.css'];

async function foutpagina(page, breedte) {
  await page.setViewportSize({ width: breedte, height: 800 });
  await page.goto('/');
  await page.evaluate(() => {
    let kaarten = '';
    for (let i = 0; i < 4; i++) {
      kaarten += '<a href="#" class="home-prod-card"><div class="home-prod-placeholder"><span>Brood</span></div>'
        + '<div class="home-prod-body"><h3 class="home-prod-name">Desembrood</h3></div>'
        + '<div class="home-prod-buy"><span class="home-prod-price">€ 4,50</span>'
        + '<span class="home-prod-per">per stuk</span></div></a>';
    }
    document.body.innerHTML = '<div class="page-layout"><main id="main" class="page-main"><div class="error-page">'
      + '<div class="error-content"><h1 class="error-title">Oeps, deze pagina bestaat niet</h1>'
      + '<div class="error-products"><div class="error-products-grid">' + kaarten + '</div></div>'
      + '<div class="error-actions"><a class="btn btn-primary">Bekijk alle producten</a></div></div></div></main></div>';
  });
  for (const css of CSS) await page.addStyleTag({ url: '/static/' + css });
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
  return page.evaluate(() => {
    const blok = document.querySelector('.error-content').getBoundingClientRect();
    return {
      links: blok.left,
      rechts: blok.right,
      breedte: blok.width,
      kolommen: getComputedStyle(document.querySelector('.error-products-grid')).gridTemplateColumns.split(' ').length,
    };
  });
}

for (const breedte of [320, 375]) {
  test(`${breedte} px: de 404 blijft binnen het scherm, één kolom`, async ({ page }) => {
    const m = await foutpagina(page, breedte);
    expect(m.links).toBeGreaterThanOrEqual(0);
    expect(m.rechts).toBeLessThanOrEqual(breedte);
    expect(m.kolommen).toBe(1);
  });
}

test('Desktop: vier kolommen van 180 px, zoals voorheen', async ({ page }) => {
  const m = await foutpagina(page, 1280);
  expect(m.kolommen).toBe(4);
  expect(m.breedte).toBe(768);
});
