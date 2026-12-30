// Browser-unit-test voor de ingredientenlijst op smal scherm
// (templates/recipes/ingredient_list.html + static/css/backoffice/ingredients-list.css,
// commitplan backoffice_nalooplijst COMMIT_19b, mockup_reparaties_2.html blok 5).
//
// De echte template wordt hier zonder server neergezet: de Django-tags worden door een kleine
// vertaler vervangen (Nederlandse tekst, geen includes), met de stylesheets uit base.html, de
// echte Alpine en het echte script. Zo meet de test de opmaak die de bakker ziet.

const { test, expect } = require('@playwright/test');

const INGREDIENTEN = [
  { id: 1, name: 'Tarwedesem', category: 'gist_desem', allergens: ['gluten'], allergen_free: false, cost_per_kg: '0.95', usage_count: 7, nutrition_complete: true },
  { id: 2, name: 'Bakkersgist', category: 'gist_desem', allergens: [], allergen_free: false, cost_per_kg: null, usage_count: 1, nutrition_complete: false },
  { id: 3, name: 'Verzonnen notenmix met hazelnoot, walnoot, sesam en een heel lange naam erachter', category: 'overig', allergens: ['nuts', 'sesame', 'peanuts', 'soy'], allergen_free: false, cost_per_kg: '1234.50', usage_count: 0, nutrition_complete: true },
  { id: 4, name: 'Zeezout', category: 'zout', allergens: [], allergen_free: true, cost_per_kg: '0.60', usage_count: 12, nutrition_complete: true },
];
const ALLERGENEN = [
  { code: 'gluten', label: 'Gluten' }, { code: 'nuts', label: 'Noten' }, { code: 'sesame', label: 'Sesam' },
  { code: 'peanuts', label: 'Pinda' }, { code: 'soy', label: 'Soja' },
];
const CATEGORIEEN = [
  { value: 'gist_desem', label: 'Gist/Desem' }, { value: 'zout', label: 'Zout' }, { value: 'overig', label: 'Overig' },
];

// Django-template naar gewone html: genoeg voor deze ene template.
function vertaal(bron) {
  const vars = {};
  let html = bron.split('{% block content %}')[1].split('{% endblock %}')[0];
  html = html.replace(/\{#[\s\S]*?#\}/g, '');
  html = html.replace(/\{% blocktranslate asvar (\w+)[\s\S]*?%\}([\s\S]*?)\{% endblocktranslate %\}/g, (_, naam, tekst) => {
    vars[naam] = tekst.replace(/\{\{ (\w+) \}\}/g, '%($1)s');
    return '';
  });
  html = html.replace(/\{% translate "([^"]*)" as (\w+) %\}/g, (_, tekst, naam) => { vars[naam] = tekst; return ''; });
  html = html.replace(/\{% translate "([^"]*)"[^%]*%\}/g, '$1');
  html = html.replace(/\{% static '([^']*)' %\}/g, '/static/$1');
  html = html.replace(/\{% url [^%]*%\}/g, '#');
  html = html.replace(/\{% (include|csrf_token)[^%]*%\}/g, '');
  html = html.replace(/\{\{ (\w+)(\|escapejs)? \}\}/g, (_, naam) => vars[naam]);
  if (/\{%|\{\{/.test(html)) throw new Error('onvertaalde tag in de template: ' + html.match(/\{[%{][^}]*\}/)[0]);
  return html;
}

async function scherm(page, breedte, ingredienten) {
  await page.setViewportSize({ width: breedte, height: 844 });
  await page.goto('/static/js/');
  const [lijst, basis] = await page.evaluate(() => Promise.all([
    fetch('/templates/recipes/ingredient_list.html').then((r) => r.text()),
    fetch('/templates/base.html').then((r) => r.text()),
  ]));
  const sheets = [...basis.matchAll(/\{% static '(css\/[^']+\.css)' %\}/g)].map((m) => '/static/' + m[1]);
  const data = (id, waarde) => `<script id="${id}" type="application/json">${JSON.stringify(waarde)}</script>`;
  await page.evaluate(([sheets, html]) => {
    window.geopend = [];
    window.loadWeetje = () => Promise.resolve(null);
    window.fetch = (url) => { window.geopend.push(url); return Promise.resolve({ ok: true, json: () => Promise.resolve({}) }); };
    document.head.innerHTML = '<meta name="viewport" content="width=device-width, initial-scale=1">'
      + sheets.map((s) => `<link rel="stylesheet" href="${s}">`).join('');
    document.body.innerHTML = html;
  }, [sheets, '<main style="padding: 16px">' + vertaal(lijst) + '</main>'
    + data('ingredients-data', ingredienten) + data('archived-ingredients-data', [])
    + data('allergens-data', ALLERGENEN) + data('allergen-hints-data', {}) + data('category-choices-data', CATEGORIEEN)]);
  // base.html laadt de bedrag-hulp voor elk backoffice-scherm (NL-23a); de prijs in de lijst leunt erop.
  await page.evaluate(() => document.documentElement.setAttribute('lang', 'nl'));
  await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/ingredient-manager.js' });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForLoadState('networkidle');
}

const doos = (page, selector) => page.locator(selector).first().boundingBox();

test('390 breed: kaartregels, niets schuift zijwaarts, alles binnen beeld', async ({ page }) => {
  await scherm(page, 390, INGREDIENTEN);
  await expect(page.locator('.ig-rij')).toHaveCount(4);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await expect(page.locator('.ig-tabel')).toBeHidden();

  // Elke regel: naam, categorie met naam, prijs, aantal recepten; de regel zelf is de actie.
  // De lijst sorteert "aandacht nodig" eerst, daarna op naam.
  const regels = await page.locator('.ig-rij').evaluateAll((rijen) => rijen.map((rij) => ({
    soort: rij.tagName,
    naam: rij.querySelector('.ig-naam').textContent,
    categorie: rij.querySelector('.ig-cat').textContent,
    prijs: rij.querySelector('.ig-prijs').textContent,
    recepten: rij.querySelector('.ig-rec').textContent,
    allergenen: [...rij.querySelectorAll('.ig-allergenen .qvp-allergen')].map((a) => a.textContent),
    stil: [...rij.querySelectorAll('.ig-stil')].filter((s) => s.offsetParent).map((s) => s.textContent.trim()),
    hoogte: rij.getBoundingClientRect().height,
    rechts: rij.getBoundingClientRect().right,
  })));
  expect(regels.map((r) => [r.soort, r.naam.slice(0, 14), r.categorie, r.prijs, r.recepten, r.allergenen])).toEqual([
    ['BUTTON', 'Bakkersgist', 'Gist/Desem', '\u2014', '1 recept', []],
    ['BUTTON', 'Tarwedesem', 'Gist/Desem', '€ 0,95', '7 recepten', ['Gluten']],
    ['BUTTON', 'Verzonnen note', 'Overig', '€ 1.234,50', '0 recepten', ['Noten', 'Sesam', 'Pinda', 'Soja']],
    ['BUTTON', 'Zeezout', 'Zout', '€ 0,60', '12 recepten', []],
  ]);
  for (const regel of regels) {
    expect(regel.hoogte).toBeGreaterThanOrEqual(44);
    expect(regel.rechts).toBeLessThanOrEqual(390);
  }
  // Zonder allergenen een regel van 44; met allergenen komt er een tweede regel bij.
  expect(regels[3].hoogte).toBeLessThan(50);
  expect(regels[1].hoogte).toBeGreaterThan(52);
  // Nog zonder voedingswaarden (in gebruik): rustige grijze tekst op een tweede regel (M5, 7 dec 2026).
  expect(regels.map((r) => r.stil)).toEqual([['voedingswaarden nog invullen'], [], [], []]);
  expect(regels[0].hoogte).toBeGreaterThan(50);
  // Prijs en aantal recepten blijven in beeld, ook naast een lange naam.
  for (const selector of ['.ig-prijs', '.ig-rec']) {
    for (const vak of await page.locator(selector).evaluateAll((els) => els.map((e) => e.getBoundingClientRect().right))) {
      expect(vak).toBeLessThanOrEqual(390);
    }
  }

  // Keuzelijst en zoekveld: volle breedte, 40 hoog, binnen beeld.
  for (const selector of ['.ig-categorie', '.ig-zoek']) {
    const vak = await doos(page, selector);
    expect(vak.x).toBeGreaterThanOrEqual(0);
    expect(vak.x + vak.width).toBeLessThanOrEqual(390);
    expect(vak.width).toBeGreaterThan(300);
    expect(vak.height).toBe(40);
  }
  // De hoofdactie staat in de paginakop en is minstens 44 hoog; die in de tabbalk is weg.
  expect((await doos(page, '.ig-kop-nieuw')).height).toBeGreaterThanOrEqual(44);
  await expect(page.locator('.ig-filters .bo-btn')).toBeHidden();
  // Drie balken onder elkaar.
  const balken = await page.locator('.ig-balk').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  expect(new Set(balken).size).toBe(3);

  // Een kaartregel opent het snelpaneel van dat ingredient.
  await page.locator('.ig-rij', { hasText: 'Zeezout' }).click();
  expect(await page.evaluate(() => window.geopend)).toEqual(['/recipes/api/ingredients/4/detail/']);
});

test('390 breed, lege lijst: geen regels en geen zijwaarts schuiven', async ({ page }) => {
  await scherm(page, 390, []);
  await expect(page.locator('.ig-rij')).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test('1366 breed: de tabel blijft zoals hij was', async ({ page }) => {
  await scherm(page, 1366, INGREDIENTEN);
  await expect(page.locator('.ig-tabel')).toBeVisible();
  await expect(page.locator('.ig-tabel thead th')).toHaveCount(5);
  await expect(page.locator('.ig-tabel tbody tr')).toHaveCount(4);
  await expect(page.locator('.ig-rijen')).toBeHidden();
  await expect(page.locator('.ig-kop-nieuw')).toBeHidden();
  await expect(page.locator('.ig-filters .bo-btn')).toBeVisible();
  await expect(page.locator('.ig-balk-kort').first()).toBeHidden();
  // De maten die eerst inline stonden.
  expect((await doos(page, '.ig-categorie')).width).toBe(140);
  expect((await doos(page, '.ig-zoek')).width).toBe(200);
  // Drie balken naast elkaar; tabbladen en filters op een regel.
  const balken = await page.locator('.ig-balk').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
  expect(new Set(balken).size).toBe(1);
  const tab = await doos(page, '.ig-tabbalk .tab');
  const filters = await doos(page, '.ig-filters');
  expect(Math.abs((tab.y + tab.height / 2) - (filters.y + filters.height / 2))).toBeLessThan(8);
});
