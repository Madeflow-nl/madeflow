// Browser-unit-test voor voorraad per variant in de webshop
// (static/js/webshop/products-page.js).
//
// Een koffie heeft knoppen per maling x gewicht. Een lege zak is niet te kiezen,
// een zak op bestelling wel; een product met 2+ varianten gaat nooit zonder
// keuze het mandje in (de kaartknop zette eerder een oude variant van een ander
// product in het mandje). Na een datumwissel worden ook variant-regels getoetst.

const { test, expect } = require('@playwright/test');

async function makeWebshop(page) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
    window.localStorage.setItem('cart', '[]');
  });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

const KOFFIE = {
  id: 1, name: 'Colombia', price: '11.00', vat_slug: 'laag',
  variants: [
    { id: 11, variant_name: 'Bonen 1 kg', price: '38.99', availability: { available: 0, sold_out: true }, is_available: true, on_order: false },
    { id: 12, variant_name: 'Bonen 250 g', price: '11.00', availability: { available: 3, sold_out: false }, is_available: true, on_order: false },
    { id: 13, variant_name: 'Cafetière 1 kg', price: '38.99', availability: null, is_available: false, on_order: true },
  ],
};

test('knopstaten: uitverkocht en te vroeg niet kiesbaar, met eigen tekst', async ({ page }) => {
  await makeWebshop(page);
  const uitkomst = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    return koffie.variants.map((v) => [c.variantKiesbaar(v), c.variantPrijsregel(v)]);
  }, KOFFIE);
  expect(uitkomst[0]).toEqual([false, 'Uitverkocht']);
  expect(uitkomst[1][0]).toBe(true);
  expect(uitkomst[2]).toEqual([false, 'Niet beschikbaar']);
});

test('uitverkochte variant selecteren doet niets', async ({ page }) => {
  await makeWebshop(page);
  const gekozen = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    c.detailVariant = null;
    c.selectDetailVariant(koffie.variants[0]);
    return c.detailVariant;
  }, KOFFIE);
  expect(gekozen).toBeNull();
});

test('kaartknop bij 2+ varianten opent het paneel en vult geen mandje', async ({ page }) => {
  await makeWebshop(page);
  const res = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    c.products = [koffie];
    c.cartQuantities = {};
    c.loadCartQuantities = function () {};
    let geopend = null;
    c.openDetailPanel = function (p) { geopend = p.name; };
    c.detailVariant = null;
    c.detailOptions = [];
    c.addToCart(koffie);
    return { geopend, mandje: JSON.parse(localStorage.getItem('cart')) };
  }, KOFFIE);
  expect(res.geopend).toBe('Colombia');
  expect(res.mandje).toEqual([]);
});

test('sluiten van het paneel laat geen oude variant hangen', async ({ page }) => {
  await makeWebshop(page);
  const res = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    c.detailVariant = koffie.variants[1];
    c.detailOptions = [{ id: 5 }];
    c.closeDetail();
    return [c.detailVariant, c.detailOptions.length];
  }, KOFFIE);
  expect(res).toEqual([null, 0]);
});

test('datumwissel toetst variant-regels: uitverkocht eruit, teveel omlaag', async ({ page }) => {
  await makeWebshop(page);
  const res = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    c.products = [koffie];
    c.loadCartQuantities = function () {};
    window.showToast = function () {};
    localStorage.setItem('cart', JSON.stringify([
      { product_id: 11, name: 'Colombia (Bonen 1 kg)', quantity: 1 },
      { product_id: 12, name: 'Colombia (Bonen 250 g)', quantity: 5 },
    ]));
    c._validateCartAfterDateSwitch();
    return JSON.parse(localStorage.getItem('cart')).map((i) => [i.product_id, i.quantity]);
  }, KOFFIE);
  expect(res).toEqual([[12, 3]]);
});

test('resterend aantal van een variant komt uit de variant zelf', async ({ page }) => {
  await makeWebshop(page);
  const rest = await page.evaluate((koffie) => {
    const c = window.__factories.webshop();
    c.products = [koffie];
    c.cartQuantities = { 12: 1 };
    return c.getRemainingCapacity(12);
  }, KOFFIE);
  expect(rest).toBe(2);
});

const EEN_OP_BESTELLING = {
  id: 2, name: 'Kenia', price: '12.00', vat_slug: 'laag',
  variants: [{ id: 21, variant_name: 'Bonen 1 kg', price: '44.00', availability: null, is_available: false, on_order: true }],
};

test('kaartknop bij één niet-kiesbare variant opent het paneel', async ({ page }) => {
  await makeWebshop(page);
  const res = await page.evaluate((kenia) => {
    const c = window.__factories.webshop();
    c.products = [kenia];
    c.cartQuantities = {};
    c.loadCartQuantities = function () {};
    let geopend = null;
    c.openDetailPanel = function (p) { geopend = p.name; };
    c.detailVariant = null;
    c.detailOptions = [];
    c.addToCart(kenia);
    return { geopend, mandje: JSON.parse(localStorage.getItem('cart')) };
  }, EEN_OP_BESTELLING);
  expect(res.geopend).toBe('Kenia');
  expect(res.mandje).toEqual([]);
});

test('kaart-id is de variant bij precies één variant, anders het product', async ({ page }) => {
  await makeWebshop(page);
  const ids = await page.evaluate(([kenia, koffie]) => {
    const c = window.__factories.webshop();
    return [c.kaartId(kenia), c.kaartId(koffie), c.kaartId({ id: 5, variants: [] })];
  }, [EEN_OP_BESTELLING, KOFFIE]);
  expect(ids).toEqual([21, 1, 5]);
});
