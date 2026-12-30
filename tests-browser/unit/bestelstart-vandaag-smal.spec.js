// Browser-unit-test: "vandaag" in het kalendervakje van de bestelstart (49T050).
// FR "aujourd’hui" was op 320 px 41 px breed in een vakje van 36 px; NL, EN en DE
// houden hun maat, desktop is ongewijzigd. Echte CSS in de volgorde van base.html.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/bestelstart-vandaag-smal.spec.js

const { test, expect } = require('@playwright/test');

const CSS = ['style.css', 'components/_cart-sidebar.css', 'components/_add-product-modal.css',
  'pages/_checkout.css', 'components/_calendar-extra.css', 'pages/_status.css',
  'pages/_order-landing.css', 'pages/_home.css', 'pages/_static.css'];
const VANDAAG = { nl: 'vandaag', en: 'today', de: 'heute', fr: 'aujourd’hui' };

async function vakje(page, taal, breedte) {
  await page.setViewportSize({ width: breedte, height: 400 });
  await page.goto('/');
  await page.evaluate(({ taal, tekst }) => {
    document.documentElement.lang = taal;
    document.documentElement.style.setProperty('--font-ui', "'Inter', sans-serif");
    let dagen = '';
    for (let i = 0; i < 7; i++) {
      dagen += `<button class="cal-day available${i === 3 ? ' today' : ''}"><span class="cal-day-num">${10 + i}</span>`
        + (i === 3 ? '<span class="cal-day-label"></span>' : '') + '</button>';
    }
    document.body.innerHTML = '<div class="page-layout"><main class="page-main"><div class="landing-section">'
      + `<div class="calendar"><div class="cal-grid">${dagen}</div></div></div></main></div>`;
    document.querySelector('.cal-day-label').textContent = tekst;
  }, { taal, tekst: VANDAAG[taal] });
  for (const css of CSS) await page.addStyleTag({ url: '/static/webshop/css/' + css });
  // Zonder overgangen: .cal-day animeert zijn maat na het laden van de CSS.
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
  return page.evaluate(() => {
    const dag = document.querySelector('.cal-day.today').getBoundingClientRect();
    const label = document.querySelector('.cal-day.today .cal-day-label');
    const r = label.getBoundingClientRect();
    const cs = getComputedStyle(label);
    return {
      binnen: r.left >= dag.left && r.right <= dag.right && r.top >= dag.top && r.bottom <= dag.bottom,
      grootte: cs.fontSize,
      spatiering: cs.letterSpacing,
    };
  });
}

for (const breedte of [320, 375]) {
  for (const taal of ['nl', 'en', 'de', 'fr']) {
    test(`${taal.toUpperCase()} op ${breedte} px: "vandaag" blijft binnen het vakje`, async ({ page }) => {
      const m = await vakje(page, taal, breedte);
      expect(m.binnen).toBe(true);
      if (taal !== 'fr') expect([m.grootte, m.spatiering]).toEqual(['7px', '0.3px']);
    });
  }
}

test('Desktop: FR en NL ongewijzigd', async ({ page }) => {
  for (const taal of ['nl', 'fr']) {
    const m = await vakje(page, taal, 1280);
    expect(m.binnen).toBe(true);
    expect([m.grootte, m.spatiering]).toEqual(['8px', '0.3px']);
  }
});
