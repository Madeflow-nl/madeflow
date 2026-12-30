// Browser-unit-test: het label "Email ongeldig" in de klantenlijst op de telefoon (NL-19a).
// orders-list.css gaf elk label in de rij 72 breed; de tekst is breder en werd afgesneden. Nu is het
// label zo breed als zijn tekst, 22 hoog, en staat het met het groepslabel op één regel onder de naam.
// Echte CSS in de volgorde van de pagina; de opbouw volgt customer_list_mobile.html.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/klantenlijst-label-smal.spec.js

const { test, expect } = require('@playwright/test');

const CSS = ['main.css', 'components/_badges.css', 'backoffice/_quickview-customer.css',
  'backoffice/orders-list.css', 'backoffice/customers-list.css'];
const LABEL = { nl: 'Email ongeldig', en: 'Email invalid', de: 'E-Mail ungültig', fr: 'E-mail invalide' };

function rij(naam, label) {
  return '<div class="row"><span class="r-body"><span class="c-info">'
    + `<span class="r-name">${naam}</span>`
    + (label ? `<span class="badge--danger">${label}</span>` : '')
    + '<span class="badge--neutral">Horeca</span></span></span>'
    + '<span class="c-mobile-right"><span class="c-badge">14</span><span class="c-mobile-total">€ 1.284</span></span></div>';
}

async function meet(page, taal) {
  await page.setViewportSize({ width: 390, height: 600 });
  await page.goto('/');
  await page.evaluate((html) => {
    document.body.innerHTML = `<div class="bo-list-page"><div class="mobile-rows" style="display:block">${html}</div></div>`;
  }, rij('Café Zonneweide', LABEL[taal]) + rij('Familie Veldkamp', ''));
  for (const css of CSS) await page.addStyleTag({ url: '/static/css/' + css });
  return page.evaluate(() => {
    const [met, zonder] = [...document.querySelectorAll('.row')];
    const label = met.querySelector('.badge--danger');
    const l = label.getBoundingClientRect();
    const stukken = document.createRange();
    stukken.selectNodeContents(label);
    const t = stukken.getBoundingClientRect();
    const naam = met.querySelector('.r-name').getBoundingClientRect();
    const groep = met.querySelector('.badge--neutral').getBoundingClientRect();
    return {
      tekstPast: t.left >= l.left && t.right <= l.right && t.width > 0,
      hoogte: Math.round(l.height),
      onderNaam: l.top >= naam.bottom,
      naastGroep: Math.abs((l.top + l.bottom) / 2 - (groep.top + groep.bottom) / 2) <= 2 && groep.left >= l.right,
      inBeeld: l.right <= window.innerWidth && document.documentElement.scrollWidth <= 390,
      rijMet: Math.round(met.getBoundingClientRect().height),
      rijZonder: Math.round(zonder.getBoundingClientRect().height),
    };
  });
}

for (const taal of Object.keys(LABEL)) {
  test(`Label ongeldig e-mailadres op 390 breed (${taal}): tekst past, onder de naam`, async ({ page }) => {
    const m = await meet(page, taal);
    expect(m.tekstPast).toBe(true);
    expect(m.hoogte).toBe(22);
    expect(m.onderNaam).toBe(true);
    expect(m.naastGroep).toBe(true);
    expect(m.inBeeld).toBe(true);
    // De rij met het label is niet merkbaar hoger dan een gewone rij (eerst 24 hoger).
    expect(m.rijMet - m.rijZonder).toBeLessThanOrEqual(4);
  });
}
