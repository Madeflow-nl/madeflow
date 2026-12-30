// Browser-unit-test met de echte CSS: de producttabel van "Wat maak je per keer" blijft in de kaart.
// Klikproef 11 dec 2026, punt 4: in een proef KG Busbrood A van 90 naar 80 stuks; de vraag "Wat
// klopt?" verscheen met twee lange knoppen en STUKS, AFWEGEN en GEBAKKEN schoven over de rand.
// Punt 8: bij een product dat per stuk rekent staat "per stuk" ook in de tabel, zoals in het
// overzicht "Wat maak je per keer".
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/recipe-maak-tabel-breedte.spec.js

const { test, expect } = require('@playwright/test');

const CSS = [
  '/static/css/components/_buttons.css',
  '/static/css/backoffice/_recipe_detail.css',
  '/static/css/backoffice/_recipe_maak.css',
];

// Dezelfde opbouw als templates/recipes/detail/_maak.html (tabel, regel, keuzerij), met de
// teksten uit het beeld p10-kolommen van de klikproef.
function tabel() {
  const rij = (naam, stuks, klein, afwegen, gebakken) => `
    <tbody>
      <tr>
        <td class="rd-batch__naam"><span>${naam}</span></td>
        <td class="rd-batch__num"><span>${stuks}</span>${klein ? `<small class="rd-maak__was">${klein}</small>` : ''}</td>
        <td class="rd-batch__num rd-maak__volgt">${afwegen}</td>
        <td class="rd-batch__num rd-maak__volgt">${gebakken}</td>
        <td class="rd-maak__wijzig"><span class="rd-maak__knoppen"><button type="button" class="bo-btn bo-btn-secondary bo-btn-sm">Wijzigen</button></span></td>
      </tr>`;
  const keuze = `
      <tr class="rd-maak__keuzerij" data-gewicht-keuze>
        <td colspan="5">
          <p class="rd-maak__noot">Je batch geeft 1328 g per stuk, KG Busbrood A is 1063 g. Wat klopt?</p>
          <span class="rd-maak__knoppen">
            <button type="button" class="bo-btn bo-btn-secondary bo-btn-sm">Het product wordt 1328 g</button>
            <button type="button" class="bo-btn bo-btn-secondary bo-btn-sm">Het product blijft 1063 g, een batch geeft dan 99 stuks</button>
          </span>
        </td>
      </tr>`;
  return `<div id="kaart" style="width: 612px; overflow: visible">
    <table class="rd-batch__tabel rd-maak__tabel">
      <thead><tr>
        <th scope="col">Product</th>
        <th scope="col" class="rd-batch__num">Stuks</th>
        <th scope="col" class="rd-batch__num">Afwegen</th>
        <th scope="col" class="rd-batch__num">Gebakken</th>
        <th scope="col" class="rd-maak__wijzig"></th>
      </tr></thead>
      ${rij('KG Busbrood A', '80', 'was 90 in v4', '1562 g', '1328 g')}${keuze}</tbody>
      ${rij('KG Busbrood B', '106 uit één batch', 'per stuk', '1176 g', '1000 g')}</tbody>
      ${rij('KG Busbrood C leeg', '100', '', '1250 g', '1063 g')}</tbody>
    </table></div>`;
}

test('met de vraag "Wat klopt?" open blijven alle kolommen binnen de kaart', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/');
  await page.evaluate((html) => { document.body.innerHTML = html; }, tabel());
  for (const url of CSS) await page.addStyleTag({ url });

  const maat = await page.evaluate(() => {
    const kaart = document.getElementById('kaart').getBoundingClientRect();
    const tabel = document.querySelector('.rd-maak__tabel').getBoundingClientRect();
    const rechts = Array.from(document.querySelectorAll('th, td')).map((c) => c.getBoundingClientRect().right);
    return { kaart: kaart.right, tabel: tabel.right, verst: Math.max(...rechts) };
  });
  expect(maat.tabel).toBeLessThanOrEqual(maat.kaart + 0.5);
  expect(maat.verst).toBeLessThanOrEqual(maat.kaart + 0.5);
});

test('op telefoonbreedte staat de vraag over de volle breedte, binnen het scherm', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await page.evaluate((html) => {
    document.body.style.margin = '0 16px';
    document.body.innerHTML = html.replace('width: 612px', 'width: 100%');
  }, tabel());
  for (const url of CSS) await page.addStyleTag({ url });

  const maat = await page.evaluate(() => {
    const kaart = document.getElementById('kaart').getBoundingClientRect();
    const vraag = document.querySelector('.rd-maak__keuzerij td').getBoundingClientRect();
    const rechts = Array.from(document.querySelectorAll('td, button')).map((c) => c.getBoundingClientRect().right);
    return { kaart: kaart.width, vraag: vraag.width, verst: Math.max(...rechts), scherm: document.documentElement.scrollWidth };
  });
  expect(maat.vraag).toBeGreaterThanOrEqual(maat.kaart - 1);
  expect(maat.verst).toBeLessThanOrEqual(390 - 16 + 0.5);
  expect(maat.scherm).toBeLessThanOrEqual(390);
});
