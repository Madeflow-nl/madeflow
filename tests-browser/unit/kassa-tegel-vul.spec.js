// Browser-unit-test: kassaTegelVul vult de kassategel met één effect (static/js/kassa/kassa_tegels.js,
// PLAN_KASSA_HANDHELD, openen). Eerder ~23 bindingen per tegel; dit test wat die bindingen deden.

const { test, expect } = require('@playwright/test');

const TEGEL = `<div class="pos-tile k-ptegel" data-t-vast="%(aantal)s vast voor online, nog %(minuten)s min">
  <div class="pos-tile-img-wrap"><img class="pos-tile-img" alt=""></div>
  <div class="pos-tile-body"><span class="pos-tile-name"></span>
    <span class="k-ptegel-prijsrij"><span class="pos-tile-price"></span></span>
  </div></div>`;

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/kassa/kassa_tegels.js' });
  await page.evaluate((html) => {
    document.body.innerHTML = html;
    window.kiezer = {
      aantal: 0, activePriceCategory: 'winkel',
      getQtyInLines() { return this.aantal; },
      formatPrice(v) { return '€' + v.toFixed(2).replace('.', ','); },
      voorraadChipText(p) { return p.voorraad === 0 ? 'Op' : ''; },
      voorraadChipClass(p) { return p.voorraad === 0 ? 'is-out' : ''; },
    };
  }, TEGEL);
});

const vul = (page, p) => page.evaluate((prod) => {
  const el = document.querySelector('.k-ptegel');
  window.kassaTegelVul(el, prod, window.kiezer);
  const zicht = (x) => !!x && x.style.display !== 'none';
  const chips = el.querySelectorAll('.pos-tile-body > .pos-voorraad-chip');
  const voorraad = [...chips].find((c) => !c.classList.contains('is-low') || c.classList.contains('is-out')) || null;
  const vast = [...chips].find((c) => c !== voorraad) || null;
  const badge = el.querySelector('.pos-tile-qty-badge');
  const label = el.querySelector('.k-ptegel-label');
  return {
    pid: el.getAttribute('data-pid'), klassen: el.className, elementen: el.querySelectorAll('*').length,
    naam: el.querySelector('.pos-tile-name').textContent, prijs: el.querySelector('.pos-tile-price').textContent,
    badge: zicht(badge) ? badge.textContent : null, badgeEerst: !badge || el.firstElementChild === badge,
    foto: zicht(el.querySelector('.pos-tile-img-wrap')) ? el.querySelector('.pos-tile-img').getAttribute('src') : null,
    label: zicht(label) ? label.textContent : null,
    voorraad: zicht(voorraad) ? voorraad.className : null,
    vast: zicht(vast) ? vast.textContent : null,
  };
}, p);

const BASIS = { id: 7, name: 'Appeltaart', prices: { winkel: { incl: '3.5' } }, image_url: '', keuzelijsten: [] };

test('teksttegel zonder aantal, label of signalen', async ({ page }) => {
  // Niets te tonen: ook geen elementen voor aantal, label of signalen (4b: elk element kost stijlwerk).
  expect(await vul(page, BASIS)).toEqual({
    pid: '7', klassen: 'pos-tile k-ptegel k-ptegel--tekst', elementen: 6, naam: 'Appeltaart', prijs: '€3,50',
    badge: null, badgeEerst: true, foto: null, label: null, voorraad: null, vast: null,
  });
});

test('aantal, foto, label, voorraad en vast voor online', async ({ page }) => {
  await page.evaluate(() => { window.kiezer.aantal = 2; });
  const smaken = { lijst_id: 1, naam: 'Smaken', min: 1, max: 2, keuzes: [{ id: 1, getal: null }, { id: 2, getal: null }] };
  const uit = await vul(page, { ...BASIS, image_url: '/f.jpg', voorraad: 0, vast_online: { aantal: 1, minuten: 4 }, keuzelijsten: [smaken] });
  expect(uit).toMatchObject({ klassen: 'pos-tile k-ptegel is-in-cart', badge: '2×', foto: '/f.jpg', label: 'Smaken',
    voorraad: 'pos-voorraad-chip is-out', vast: '1 vast voor online, nog 4 min' });
});

test('weer leeg: aantal en signalen gaan weg', async ({ page }) => {
  await page.evaluate(() => { window.kiezer.aantal = 1; });
  await vul(page, { ...BASIS, voorraad: 0 });
  await page.evaluate(() => { window.kiezer.aantal = 0; });
  expect(await vul(page, { ...BASIS, _unavailable: true })).toMatchObject({
    klassen: 'pos-tile k-ptegel k-ptegel--tekst is-unavailable', badge: null, voorraad: null });
});
