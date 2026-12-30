// Zachte scroll na een keuze (docs/features/checkout-post.md, punt 3): de pagina
// springt niet voorbij iets wat de klant moet lezen.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-scroll.spec.js

const { test, expect } = require('@playwright/test');

async function pagina(page, tussenHoogte) {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.evaluate((h) => {
    document.head.insertAdjacentHTML('beforeend', '<meta name="viewport" content="width=device-width, initial-scale=1.0">');
    document.body.style.margin = '0';
    document.body.innerHTML =
      '<div style="height:700px">tegels</div>' +
      '<div id="lees" style="height:' + h + 'px">We versturen donderdag 8 oktober.</div>' +
      '<div id="doel" style="height:600px">Jouw gegevens</div>' +
      '<div style="height:2000px"></div>';
  }, tussenHoogte);
  await expect.poll(() => page.evaluate(() => window.innerHeight)).toBe(844);
  await page.addScriptTag({ url: '/static/js/webshop/checkout-scroll.js' });
}

test('afstand: in beeld, net eronder, ver weg', async ({ page }) => {
  await pagina(page, 0);
  const r = await page.evaluate(() => [
    CheckoutScroll.afstand(300, 844),
    CheckoutScroll.afstand(-50, 844),
    CheckoutScroll.afstand(900, 844),
    CheckoutScroll.afstand(844 + 500, 844),
  ]);
  expect(r[0]).toBe(0);
  expect(r[1]).toBe(0);
  expect(r[2]).toBeGreaterThan(0);
  expect(r[3]).toBe(0);
});

test('doel al in beeld: geen scroll', async ({ page }) => {
  await pagina(page, 0);  // doel begint op 700 px, scherm is 844 hoog
  await page.evaluate(() => CheckoutScroll.naar('#doel'));
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test('leesblok ertussen: geen scroll', async ({ page }) => {
  await pagina(page, 400);  // doel op 1100 px: 256 px onder de rand
  await page.evaluate(() => CheckoutScroll.naar('#doel'));
  await page.waitForTimeout(400);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test('doel net onder de rand: zachte scroll tot de bovenkant in beeld is', async ({ page }) => {
  await pagina(page, 200);  // doel op 900 px: 56 px onder de rand
  await page.evaluate(() => CheckoutScroll.naar('#doel'));
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeGreaterThan(0);
  const top = await page.evaluate(() => document.querySelector('#doel').getBoundingClientRect().top);
  expect(top).toBeLessThan(844);
  expect(top).toBeGreaterThan(400);  // niet bovenaan geplakt: wat erboven stond blijft deels zichtbaar
});

test('onbekend element: niets', async ({ page }) => {
  await pagina(page, 0);
  expect(await page.evaluate(() => CheckoutScroll.naar('#bestaat-niet'))).toBe(0);
});
