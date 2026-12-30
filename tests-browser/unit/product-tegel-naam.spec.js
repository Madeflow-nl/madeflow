// Browser-unit-test: de productnaam in de tegel van de backoffice-kiezer staat er helemaal (NL-18).
// Een woord breder dan de tegel werd afgesneden ("Rozijnenbroo") en een lange naam stopte na twee
// regels. Nu breekt de naam binnen het woord af en krijgt hij de regels die nodig zijn; de tegel
// wordt hoger. De kassategel (.k-ptegel) valt buiten de regel en houdt exact zijn maten.
// Echte CSS: main.css, pos.css, de kiezer-css en voor de kassa kassa_stijl.css en tegels.css.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/product-tegel-naam.spec.js

const { test, expect } = require('@playwright/test');

const KORT = 'Desembrood';
const NAMEN = ['Rozijnenbrood', 'Chocoladehazelnootkrokantbrood', 'Desembrood met walnoten, dadel en honing'];
const REGEL = ':not(.k-ptegel)';

function tegel(naam, extra) {
  return `<div class="pos-tile ${extra}"><div class="pos-tile-img-wrap"><div class="pos-tile-avatar">Br</div></div>`
    + `<div class="pos-tile-body"><span class="pos-tile-name">${naam}</span>`
    + '<span class="pos-tile-price">€ 4,95</span></div></div>';
}

// Eén kolom van precies de tegelbreedte: 96 op de computer, 72 onder de 900 breed (pos.css).
async function pagina(page, tegelbreedte, kassa) {
  await page.setViewportSize({ width: tegelbreedte === 72 ? 390 : 1366, height: 800 });
  await page.goto('/');
  await page.evaluate(({ html, kassa, breedte }) => {
    document.documentElement.lang = 'nl';
    document.body.className = kassa ? 'kassa' : '';
    document.body.innerHTML = `<div class="pos-product-grid" style="width:${breedte}px;padding:0;align-items:start">${html}</div>`;
  }, { html: [KORT, ...NAMEN].map((n) => tegel(n, kassa ? 'k-ptegel' : '')).join(''), kassa, breedte: tegelbreedte });
  const css = ['main.css', 'backoffice/pos.css', 'components/_picker_diversen.css'];
  if (kassa) css.push('kassa/kassa_stijl.css', 'kassa/tegels.css');
  for (const bestand of css) await page.addStyleTag({ url: '/static/css/' + bestand });
  await page.addStyleTag({ content: '*, *::before, *::after { transition: none !important; }' });
}

function meet(page) {
  return page.evaluate(() => [...document.querySelectorAll('.pos-tile')].map((el) => {
    const naam = el.querySelector('.pos-tile-name');
    const t = el.getBoundingClientRect();
    const stukken = document.createRange();
    stukken.selectNodeContents(naam);
    const cs = getComputedStyle(naam);
    return {
      breedte: Math.round(t.width),
      hoogte: Math.round(t.height * 100) / 100,
      naamHoogte: Math.round(naam.getBoundingClientRect().height * 100) / 100,
      // Elk stuk tekst ligt binnen de tegel en niets is weggeknipt.
      heel: [...stukken.getClientRects()].every((r) => r.left >= t.left - 0.5 && r.right <= t.right + 0.5
        && r.top >= t.top && r.bottom <= t.bottom + 0.5)
        && !(cs.overflow === 'hidden' && (naam.scrollWidth > naam.clientWidth || naam.scrollHeight > naam.clientHeight)),
      stijl: [cs.display, cs.webkitLineClamp, cs.overflow, cs.overflowWrap, cs.hyphens].join(' | '),
    };
  }));
}

// Haalt de regel van NL-18 weg: zo is "voorheen" te meten met verder exact dezelfde css.
function zonderRegel(page) {
  return page.evaluate((deel) => {
    let weg = 0;
    for (const blad of document.styleSheets) {
      for (let i = blad.cssRules.length - 1; i >= 0; i--) {
        if ((blad.cssRules[i].selectorText || '').includes(deel)) { blad.deleteRule(i); weg += 1; }
      }
    }
    return weg;
  }, REGEL);
}

for (const breedte of [96, 72]) {
  test(`Backoffice-tegel van ${breedte}: lange naam staat er helemaal, de tegel wordt hoger`, async ({ page }) => {
    await pagina(page, breedte, false);
    const [kort, ...lang] = await meet(page);
    expect(kort.breedte).toBe(breedte);
    expect(kort.heel).toBe(true);
    for (const [i, t] of lang.entries()) {
      expect(t.heel, NAMEN[i]).toBe(true);
      expect(t.breedte, NAMEN[i]).toBe(breedte);
    }
    // De naam van 40 tekens heeft meer dan twee regels nodig: de tegel groeit mee.
    expect(lang[2].hoogte).toBeGreaterThan(kort.hoogte);

    // Zonder de regel is het oude gedrag terug: minstens één naam is afgesneden.
    expect(await zonderRegel(page)).toBe(1);
    const voorheen = await meet(page);
    expect(voorheen.slice(1).some((t) => !t.heel)).toBe(true);
  });

  test(`Kassategel van ${breedte}: maten en afkapping exact als voorheen`, async ({ page }) => {
    await pagina(page, breedte, true);
    const nu = await meet(page);
    for (const t of nu) expect(t.stijl).toBe('flow-root | 2 | hidden | normal | manual');
    expect(await zonderRegel(page)).toBe(1);
    expect(await meet(page)).toEqual(nu);
  });
}
