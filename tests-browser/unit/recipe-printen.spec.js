// "Recept printen" (productowner 9 dec 2026, "1a"; vervangt "Bakkaart printen", dat het werkvel van vandaag
// gaf): het recept zoals het op het scherm staat, op het gekozen aantal, met naam, aantal, datum en
// in een proef de proefnaam. Ingeklapte blokken gaan open voor het printen en daarna weer dicht.

const { test, expect } = require('@playwright/test');

const MOD = '/static/js/sheets/recipe-detail/printen.js';

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('printkop: naam, aantal keer het recept, datum en de proef', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    document.documentElement.lang = 'nl';
    const m = await import(mod);
    const s = Object.assign({ recipeName: 'Pain de campagne', weergaveGetoond: () => 37, proefInScherm: () => 'eind9-pdc',
      afdruk: { bakkerij: 'Bakkerij "De Halm"', logo: '/media/logo.png', kleuren: {} } }, m.printenMixin);
    const een = Object.assign({}, s, { weergaveGetoond: () => 1, proefInScherm: () => '' });
    return [s.printKop(new Date(2026, 11, 9)), een.printKop(new Date(2026, 11, 9))];
  }, MOD);
  expect(r[0]).toEqual({ naam: 'Pain de campagne', aantal: '37 keer het recept', datum: '9 december 2026', proef: 'eind9-pdc', bakkerij: 'Bakkerij "De Halm"', logo: '/media/logo.png' });
  expect(r[1]).toMatchObject({ aantal: '1 keer het recept', proef: '' });
});

test('printen: dichte blokken open tijdens het printen, daarna weer dicht', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const open = { id: 1, collapsed: false };
    const dicht = { id: 2, collapsed: true };
    const s = Object.assign({ recipeName: 'Brood', cards: [open, dicht], weergaveGetoond: () => 1, proefInScherm: () => '' }, m.printenMixin);
    const tijdens = [];
    window.print = () => { tijdens.push(s.cards.map((c) => c.collapsed)); };
    await s.receptPrinten();
    window.dispatchEvent(new Event('afterprint'));
    return { tijdens, na: s.cards.map((c) => c.collapsed), printen: s.printen };
  }, MOD);
  expect(r.tijdens).toEqual([[false, false]]);
  expect(r.na).toEqual([false, true]);
  expect(r.printen).toBe(false);
});

// De productowner 9 dec ("maak het mooi, in stijl van de andere prints"): de voet op elk vel zoals het
// werkvel, met de kleuren van de bakkerij; aanhalingstekens in een naam breken de stijl niet.
test('voet per vel en kleuren van de bakkerij', async ({ page }) => {
  const r = await page.evaluate(async (mod) => {
    const m = await import(mod);
    const kop = { naam: 'Brood "rond"', bakkerij: 'De Halm', datum: '9 december 2026' };
    const s = Object.assign({ afdruk: { kleuren: { accent: '#b5651d', text_light: '#8a7a6a' } } }, m.printenMixin);
    s._printStijlZetten(kop);
    return {
      stijl: m.paginaStijl(kop),
      element: document.getElementById('rp-pagina').textContent === m.paginaStijl(kop),
      accent: document.documentElement.style.getPropertyValue('--rp-accent'),
      licht: document.documentElement.style.getPropertyValue('--rp-text-light'),
    };
  }, MOD);
  expect(r.stijl).toBe('@page { @bottom-left { content: "Recept · Brood \\"rond\\" · De Halm · 9 december 2026"; } @bottom-right { content: "vel " counter(page) " van " counter(pages); } }');
  expect(r.element).toBe(true);
  expect(r.accent).toBe('#b5651d');
  expect(r.licht).toBe('#8a7a6a');
});
