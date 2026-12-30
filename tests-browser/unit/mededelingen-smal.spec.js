// Browser-unit-test: het tabblad Mededelingen past op de telefoon (NL-19a).
// De tabel met zeven kolommen liep uit beeld; nu is elke mededeling een kaart. Op 390 breed is de
// pagina niet breder dan het scherm en is elke actieknop minstens 44 hoog en binnen beeld; op de
// computer staat een mededeling op één compacte regel met knoppen van 32.
// Echte CSS in de volgorde van de pagina; de opbouw volgt templates/settings/_tab_mededelingen.html.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mededelingen-smal.spec.js

const { test, expect } = require('@playwright/test');

const CSS = ['main.css', 'components/_badges.css', 'components/_buttons.css', 'backoffice/settings.css',
  'backoffice/settings-webshop.css'];
const KNOPPEN = {
  nl: ['Bewerken', 'Uit zetten', 'Verwijderen'],
  de: ['Bearbeiten', 'Ausschalten', 'Löschen'],
  fr: ['Modifier', 'Désactiver', 'Supprimer'],
};
const LANG = 'Vanaf januari bakken wij op woensdag ook desembrood met walnoten en vijgen, bestel op tijd';

function kaart(titel, knoppen) {
  const gegeven = (label, waarde) => `<span class="med-gegeven"><span class="med-lees">${label}</span>`
    + `<span class="med-waarde">${waarde}</span></span>`;
  const kanalen = ['Banner', 'Bevestigingsmail', 'Wijzigingsmail', 'Klaar-mail', 'Factuurmail']
    .map((k) => `<span class="med-kanaal">${k}</span>`).join(' ');
  return '<div class="med-rij"><div class="med-hoofd">'
    + `<div class="med-kop"><h3 class="med-titel"><a href="#">${titel}</a></h3>`
    + '<span class="badge--success med-status">Actief</span></div>'
    + `<div class="med-sub">${gegeven('Blokkeert', 'Ja')}${gegeven('Locatie', 'Alle locaties')}${gegeven('Kanalen', kanalen)}</div></div>`
    + '<div class="med-periode"><span class="med-lees">Periode</span><span class="med-waarde">24 sep 2026 - 24 dec 2026</span></div>'
    + `<div class="med-acties"><a href="#" class="bo-btn bo-btn-secondary med-knop">${knoppen[0]}</a>`
    + `<form method="post"><button type="submit" class="bo-btn bo-btn-secondary med-knop">${knoppen[1]}</button></form>`
    + `<form method="post"><button type="submit" class="bo-btn bo-btn-secondary med-knop med-knop--gevaar">${knoppen[2]}</button></form>`
    + '</div></div>';
}

async function pagina(page, breedte, taal) {
  await page.setViewportSize({ width: breedte, height: 800 });
  await page.goto('/');
  await page.evaluate((html) => {
    document.body.innerHTML = `<div class="settings-page bo-list-page"><div class="med-lijst">${html}</div></div>`;
  }, kaart('Gesloten met kerst', KNOPPEN[taal]) + kaart(LANG, KNOPPEN[taal]));
  for (const css of CSS) await page.addStyleTag({ url: '/static/css/' + css });
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
  return page.evaluate(() => ({
    breedte: document.documentElement.scrollWidth,
    rijen: [...document.querySelectorAll('.med-rij')].map((e) => Math.round(e.getBoundingClientRect().height)),
    knoppen: [...document.querySelectorAll('.med-knop')].map((e) => {
      const r = e.getBoundingClientRect();
      const stukken = document.createRange();
      stukken.selectNodeContents(e);
      const t = stukken.getBoundingClientRect();
      return { hoogte: Math.round(r.height), inBeeld: r.left >= 0 && r.right <= window.innerWidth,
        tekstPast: t.left >= r.left && t.right <= r.right, kleur: getComputedStyle(e).backgroundColor };
    }),
    status: Math.round(document.querySelector('.med-status').getBoundingClientRect().height),
    volgorde: [...document.querySelectorAll('.med-rij:first-child .med-lees')]
      .sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top || a.getBoundingClientRect().left - b.getBoundingClientRect().left)
      .map((e) => e.textContent),
  }));
}

for (const taal of Object.keys(KNOPPEN)) {
  test(`Mededelingen op 390 breed (${taal}): niets buiten beeld, knoppen 44 hoog`, async ({ page }) => {
    const m = await pagina(page, 390, taal);
    expect(m.breedte).toBeLessThanOrEqual(390);
    expect(m.knoppen).toHaveLength(6);
    for (const knop of m.knoppen) {
      expect(knop.hoogte).toBeGreaterThanOrEqual(44);
      expect(knop.inBeeld).toBe(true);
      expect(knop.tekstPast).toBe(true);
    }
    expect(m.status).toBe(22);
    // Op de telefoon staat de periode bovenaan de gegevens.
    expect(m.volgorde).toEqual(['Periode', 'Blokkeert', 'Locatie', 'Kanalen']);
  });
}

test('Mededelingen op de computer: één compacte regel, knoppen 32 en niet goud', async ({ page }) => {
  const m = await pagina(page, 1366, 'nl');
  expect(m.breedte).toBeLessThanOrEqual(1366);
  expect(m.rijen[0]).toBeLessThanOrEqual(60);
  for (const knop of m.knoppen) {
    expect(knop.hoogte).toBe(32);
    expect(knop.inBeeld).toBe(true);
  }
  // De verzendknoppen nemen niet de gevulde stijl van button[type="submit"] over.
  expect(new Set(m.knoppen.map((k) => k.kleur)).size).toBe(1);
});
