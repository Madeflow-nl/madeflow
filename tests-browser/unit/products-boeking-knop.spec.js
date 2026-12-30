// Browser-unit-test voor de boekknop op de productkaart en in het productpaneel
// (static/js/webshop/products-page.js, boekKnopTekst en boekLinkVoor).
//
// Een boeking (workshop) heeft geen "In mandje" maar "Kies je zondag": de knop
// gaat naar de boeklink /boek/<id>/ (docs/features/boeking-product.md), met de
// aangevinkte opties als ?opties=<id>,<id>. Een gewoon product verandert niet.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/products-boeking-knop.spec.js

const { test, expect } = require('@playwright/test');

async function makeWebshop(page) {
  await page.goto('/');
  await page.evaluate(() => {
    // Een NL-pagina: de boekdag volgt de paginataal (46T016).
    document.documentElement.setAttribute('lang', 'nl');
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function roep(page, naam, args) {
  return page.evaluate(({ naam, args }) => {
    const w = window.__factories.webshop();
    return w[naam].apply(w, args);
  }, { naam, args });
}

const WORKSHOP = { id: 2785, is_boeking: true, available_days: [7], options: [{ id: 146 }] };

test('boeking met alleen zondag: "Kies je zondag"', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekKnopTekst', [WORKSHOP])).toBe('Kies je zondag');
  expect(await roep(page, 'boekKnopTekst', [{ is_boeking: true, available_days: ['7'] }])).toBe('Kies je zondag');
});

test('boeking zonder of met meerdere vaste dagen: "Kies je datum"', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekKnopTekst', [{ is_boeking: true, available_days: [] }])).toBe('Kies je datum');
  expect(await roep(page, 'boekKnopTekst', [{ is_boeking: true }])).toBe('Kies je datum');
  expect(await roep(page, 'boekKnopTekst', [{ is_boeking: true, available_days: [6, 7] }])).toBe('Kies je datum');
});

test('boeklink zonder opties: geen querystring', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekLinkVoor', [WORKSHOP, []])).toBe('/boek/2785/');
  expect(await roep(page, 'boekLinkVoor', [WORKSHOP])).toBe('/boek/2785/');
});

test('boeklink met opties: gesorteerde ids, alleen cijfers', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekLinkVoor', [WORKSHOP, [{ id: 146 }]])).toBe('/boek/2785/?opties=146');
  expect(await roep(page, 'boekLinkVoor', [WORKSHOP, [{ id: 200 }, { id: 31 }]])).toBe('/boek/2785/?opties=31,200');
  expect(await roep(page, 'boekLinkVoor', [WORKSHOP, [{ id: '7x' }, { id: 12 }]])).toBe('/boek/2785/?opties=12');
});

test('kaart: boeking met opties opent eerst het paneel, zonder opties direct de boeklink', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekViaPaneel', [WORKSHOP])).toBe(true);
  expect(await roep(page, 'boekViaPaneel', [{ id: 9, is_boeking: true, options: [] }])).toBe(false);
  expect(await roep(page, 'boekViaPaneel', [{ id: 9, is_boeking: true }])).toBe(false);
});

// Template-niveau: render de echte kaart- en paneel-markup is te zwaar voor een
// unit-test; de render-check doet dat. Hier alleen: een gewoon product valt
// buiten de boekhelpers (de templates tonen dan de bestaande knoppen).
test('gewoon product: geen boekknop', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'isBoeking', [{ id: 1, is_boeking: false }])).toBe(false);
  expect(await roep(page, 'isBoeking', [{ id: 1 }])).toBe(false);
  expect(await roep(page, 'isBoeking', [WORKSHOP])).toBe(true);
});

// Koude blik (26 sep): variantkeuze en handmatig "Uitverkocht" mogen niet stil wegvallen.
const MET_VARIANTEN = { id: 50, is_boeking: true, available_days: [7], options: [], variants: [{ id: 51 }, { id: 52 }] };

test('boeking met varianten: kaart opent eerst het paneel', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekViaPaneel', [MET_VARIANTEN])).toBe(true);
});

test('paneel: zonder gekozen variant geblokkeerd, met variant linkt naar de variant', async ({ page }) => {
  await makeWebshop(page);
  expect(await roep(page, 'boekGeblokkeerd', [MET_VARIANTEN, null])).toBe(true);
  expect(await roep(page, 'boekGeblokkeerd', [MET_VARIANTEN, { id: 52 }])).toBe(false);
  expect(await roep(page, 'boekPaneelLink', [MET_VARIANTEN, { id: 52 }, []])).toBe('/boek/52/');
  expect(await roep(page, 'boekPaneelLink', [WORKSHOP, null, [{ id: 146 }]])).toBe('/boek/2785/?opties=146');
});

test('handmatig uitverkocht: geblokkeerd met de tekst "Uitverkocht"', async ({ page }) => {
  await makeWebshop(page);
  const dicht = Object.assign({}, WORKSHOP, { badge_type: 'soldout' });
  expect(await roep(page, 'boekGeblokkeerd', [dicht, null])).toBe(true);
  expect(await roep(page, 'boekPaneelTekst', [dicht])).toBe('Uitverkocht');
  expect(await roep(page, 'boekPaneelTekst', [WORKSHOP])).toBe('Kies je zondag');
  expect(await roep(page, 'boekGeblokkeerd', [WORKSHOP, null])).toBe(false);
});

test('boeking met eigen tekst aan: geen tekst-meerprijs (de boeklink neemt geen tekst mee)', async ({ page }) => {
  await makeWebshop(page);
  const fee = await page.evaluate(() => {
    const w = window.__factories.webshop();
    const uit = (p) => {
      w.selectedProduct = p;
      w.detailCustomTextEnabled = true;
      w.detailCustomText = 'Voor Paul';
      return w.detailCustomTextActiveFee;
    };
    return {
      boeking: uit({ id: 1, is_boeking: true, allows_custom_text: true, custom_text_fee: '2.50' }),
      gewoon: uit({ id: 2, is_boeking: false, allows_custom_text: true, custom_text_fee: '2.50' }),
    };
  });
  expect(fee).toEqual({ boeking: 0, gewoon: 2.5 });
});
