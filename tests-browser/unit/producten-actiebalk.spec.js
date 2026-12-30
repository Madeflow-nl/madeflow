// Browser-unit-test: de actiebalk van de lijst Producten verschuift de regels niet (nalooplijst punt 31).
// De balk stond boven de tabel en duwde alles 53 px omlaag (op 390 px: 133 px); de tweede klik viel dan
// op een andere regel. Nu ligt hij over de kopregel, rechts van het vakje "alles selecteren".
// Echte CSS in de volgorde van base.html en products/list.html; de opbouw volgt de template.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/producten-actiebalk.spec.js

const { test, expect } = require('@playwright/test');

const CSS = ['css/main.css', 'css/components/_tables.css', 'css/components/_desktop-table.css',
  'css/components/_buttons.css', 'css/components/_tabs.css', 'css/backoffice/_quickview-product.css',
  'css/backoffice/orders-list.css', 'css/backoffice/products-list.css'];

const KNOPPEN = ['Deactiveren', 'Webshop aan', 'Webshop uit', 'Categorie', 'Archiveren'];

async function lijst(page, breedte) {
  await page.setViewportSize({ width: breedte, height: 773 });
  await page.goto('/');
  await page.evaluate((knoppen) => {
    let regels = '';
    let rijen = '';
    for (const naam of ['Appelkruimel', 'Boerenwit', 'Duinrogge']) {
      regels += '<tr><td class="dt-check"><input type="checkbox"></td><td><div class="p-cell">'
        + '<span class="p-info"><span class="p-name">' + naam + '</span></span></div></td>'
        + '<td class="dt-amount">€ 4,50</td></tr>';
      rijen += '<div class="row"><span class="r-body"><span class="p-info"><span class="r-name">' + naam
        + '</span></span></span></div>';
    }
    document.body.innerHTML = '<div class="products-list bo-list-page"><div class="table-card">'
      + '<div class="pl-lijst">'
      + '<div class="bulk-bar" style="display: none"><span>1 geselecteerd</span><div class="bulk-bar-actions">'
      + knoppen.map((k) => '<button class="bo-btn bo-btn-secondary bo-btn-sm">' + k + '</button>').join('')
      + '</div></div>'
      + '<div class="mobile-rows">' + rijen + '</div>'
      + '<table class="desktop-table"><thead><tr><th class="dt-check"><input type="checkbox"></th>'
      + '<th class="sortable-th">Product <span class="sort-tri"></span></th>'
      + '<th class="sortable-th dt-amount">Prijs <span class="sort-tri"></span></th></tr></thead>'
      + '<tbody>' + regels + '</tbody></table></div></div></div>';
  }, KNOPPEN);
  for (const css of CSS) await page.addStyleTag({ url: '/static/' + css });
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
  const meet = () => page.evaluate(() => {
    const vak = (el) => {
      const r = el.getBoundingClientRect();
      return { boven: r.top, onder: r.bottom, links: r.left, rechts: r.right };
    };
    const smal = window.innerWidth < 768;
    const balk = document.querySelector('.bulk-bar');
    return {
      regel: vak(document.querySelector(smal ? '.mobile-rows .row' : '.desktop-table tbody tr')),
      kop: smal ? null : vak(document.querySelector('.desktop-table thead')),
      alles: smal ? null : vak(document.querySelector('.desktop-table thead input')),
      balk: balk.style.display === 'none' ? null : vak(balk),
      knoppen: [...balk.querySelectorAll('button')].map((k) => k.getBoundingClientRect().height),
      schermhoogte: window.innerHeight,
    };
  });
  const voor = await meet();
  await page.evaluate(() => { document.querySelector('.bulk-bar').style.display = ''; });
  return { voor, na: await meet() };
}

for (const breedte of [1366, 768]) {
  test(`${breedte} px: de balk ligt over de kopregel en regel 1 blijft staan`, async ({ page }) => {
    const { voor, na } = await lijst(page, breedte);
    expect(na.regel.boven).toBe(voor.regel.boven);
    expect(na.kop.boven).toBe(voor.kop.boven);
    // Over de kopregel, niet over regel 1.
    expect(na.balk.boven).toBe(na.kop.boven);
    expect(na.balk.onder).toBeLessThanOrEqual(na.regel.boven);
    expect(na.balk.onder).toBeGreaterThan(na.kop.boven + 30);
    // Het vakje "alles selecteren" blijft vrij, anders is deselecteren niet meer te bereiken.
    expect(na.balk.links).toBeGreaterThanOrEqual(na.alles.rechts);
    for (const hoogte of na.knoppen) expect(hoogte).toBeGreaterThanOrEqual(32);
  });
}

test('390 px: de balk staat onderaan het scherm, regel 1 blijft staan, knoppen 44 hoog', async ({ page }) => {
  const { voor, na } = await lijst(page, 390);
  expect(na.regel.boven).toBe(voor.regel.boven);
  expect(na.balk.boven).toBeGreaterThanOrEqual(na.regel.onder);
  expect(na.balk.onder).toBe(na.schermhoogte);
  expect(na.balk.links).toBe(0);
  expect(na.balk.rechts).toBe(390);
  for (const hoogte of na.knoppen) expect(hoogte).toBeGreaterThanOrEqual(44);
});
