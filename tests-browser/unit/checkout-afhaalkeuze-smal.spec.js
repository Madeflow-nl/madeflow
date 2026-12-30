// Browser-unit-test: keuzelijst afhaallocatie op een smalle telefoon (49T049).
// FR "Choisissez un point de retrait" werd op 320 px afgekapt; NL houdt zijn maat.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-afhaalkeuze-smal.spec.js

const { test, expect } = require('@playwright/test');

const TEKST = {
  nl: 'Kies een afhaallocatie',
  en: 'Choose a collection point',
  de: 'Wähle einen Abholort',
  fr: 'Choisissez un point de retrait',
};

async function laad(page, taal, breedte) {
  await page.setViewportSize({ width: breedte, height: 400 });
  await page.goto('/');
  await page.evaluate(({ taal, tekst }) => {
    document.documentElement.lang = taal;
    document.body.innerHTML = '<div class="checkout-page"><div class="section"><p class="section-label">X</p>' +
      '<div class="location-select-wrap"><select class="field-input location-select">' +
      '<option value="" disabled selected></option></select></div></div></div>';
    document.querySelector('option').textContent = tekst;
  }, { taal, tekst: TEKST[taal] });
  await page.addStyleTag({ url: '/static/webshop/css/style.css' });
  await page.addStyleTag({ url: '/static/webshop/css/pages/_checkout.css' });
}

function maat(page) {
  return page.evaluate(() => {
    const s = document.querySelector('select');
    const sectie = document.querySelector('.section');
    const cs = getComputedStyle(s);
    const ss = getComputedStyle(sectie);
    const binnen = sectie.clientWidth - parseFloat(ss.paddingLeft) - parseFloat(ss.paddingRight);
    const c = document.createElement('canvas').getContext('2d');
    c.font = `${cs.fontSize} ${cs.fontFamily}`;
    return {
      breedte: s.getBoundingClientRect().width,
      binnen,
      links: parseFloat(cs.paddingLeft),
      tekst: c.measureText(s.options[0].text).width,
    };
  });
}

test('NL op 320 px: veld en ruimte ongewijzigd', async ({ page }) => {
  await laad(page, 'nl', 320);
  const m = await maat(page);
  expect(m.links).toBe(14);
  expect(m.breedte).toBe(m.binnen);
});

for (const taal of ['en', 'de', 'fr']) {
  test(`${taal.toUpperCase()} op 320 px: de hele keuzetekst past naast de pijl`, async ({ page }) => {
    await laad(page, taal, 320);
    const m = await maat(page);
    expect(m.links).toBe(8);
    expect(m.breedte).toBe(m.binnen + 16);
    // Rand, linkerruimte en 24 px voor de pijl; 10 % reserve voor een bredere winkelletter.
    expect(1 + m.links + m.tekst * 1.1 + 24).toBeLessThanOrEqual(m.breedte);
  });
}

test('FR op 401 px en breder: gewone maat', async ({ page }) => {
  await laad(page, 'fr', 401);
  const m = await maat(page);
  expect(m.links).toBe(14);
  expect(m.breedte).toBe(m.binnen);
});
