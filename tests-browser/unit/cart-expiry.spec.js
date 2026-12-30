// Browser-unit-test voor de mandje-houdbaarheid in
// static/js/webshop/cart-expiry.js.
//
// Het webshop-mandje leeft in localStorage en verliep tot nu toe nooit: klanten
// vonden een brood van vorige week terug in hun mandje. Dit script wist een mandje
// dat 48 uur niet is aangeraakt. Te streng = een klant verliest zijn mandje tussen
// twee avonden door; te soepel = de verwarring is terug. Vandaar deze grenzen als
// test.
//
// Draait lokaal via playwright.unit.config.js (geen server/auth). cart-expiry.js is
// een IIFE die window.CartExpiry zet (geen ES-module) en die bij het laden meteen
// opruimt, dus elke test vult localStorage vóór addScriptTag.

const { test, expect } = require('@playwright/test');

const SCRIPT = '/static/js/webshop/cart-expiry.js';
const HOUR = 60 * 60 * 1000;

const CART = JSON.stringify([{ product_id: 1, name: 'Zondagsbrood', price: '4.25', quantity: 2 }]);

test.beforeEach(async ({ page }) => {
  await page.goto('/');
  await page.evaluate(() => localStorage.clear());
});

/** Zet mandje + stempel klaar en laad daarna pas het script (dat meteen opruimt). */
async function loadWith(page, { cart, ageMs }) {
  await page.evaluate(
    ([c, age]) => {
      if (c !== null) {
        localStorage.setItem('cart', c);
      }
      if (age !== null) {
        localStorage.setItem('cart_saved_at', String(Date.now() - age));
      }
    },
    [cart === undefined ? null : cart, ageMs === undefined ? null : ageMs]
  );
  await page.addScriptTag({ url: SCRIPT });
}

function storedCart(page) {
  return page.evaluate(() => localStorage.getItem('cart'));
}

test.describe('isStale (pure grenzen)', () => {
  test.beforeEach(async ({ page }) => {
    await page.addScriptTag({ url: SCRIPT });
  });

  async function isStale(page, ageMs) {
    return page.evaluate(
      (age) => window.CartExpiry.isStale(String(Date.now() - age), Date.now()),
      ageMs
    );
  }

  test('vers mandje blijft', async ({ page }) => {
    expect(await isStale(page, 0)).toBe(false);
  });

  test('47 uur oud blijft', async ({ page }) => {
    expect(await isStale(page, 47 * HOUR)).toBe(false);
  });

  test('49 uur oud is verlopen', async ({ page }) => {
    expect(await isStale(page, 49 * HOUR)).toBe(true);
  });

  test('geen stempel telt als verlopen', async ({ page }) => {
    expect(await page.evaluate(() => window.CartExpiry.isStale(null, Date.now()))).toBe(true);
  });

  test('onleesbare stempel telt als verlopen', async ({ page }) => {
    expect(await page.evaluate(() => window.CartExpiry.isStale('gisteren', Date.now()))).toBe(true);
  });

  test('stempel in de toekomst (verzette klok) bewaart het mandje', async ({ page }) => {
    expect(await isStale(page, -5 * HOUR)).toBe(false);
  });
});

test.describe('opruimen bij laden', () => {
  test('mandje van 2 uur oud blijft staan', async ({ page }) => {
    await loadWith(page, { cart: CART, ageMs: 2 * HOUR });
    expect(await storedCart(page)).toBe(CART);
  });

  test('mandje van vorige week is weg', async ({ page }) => {
    await loadWith(page, { cart: CART, ageMs: 7 * 24 * HOUR });
    expect(await storedCart(page)).toBe(null);
    expect(await page.evaluate(() => localStorage.getItem('cart_saved_at'))).toBe(null);
  });

  test('bestaand mandje zonder stempel is weg', async ({ page }) => {
    await loadWith(page, { cart: CART });
    expect(await storedCart(page)).toBe(null);
  });

  test('onleesbaar mandje wordt opgeruimd', async ({ page }) => {
    await loadWith(page, { cart: 'niet-eens-json', ageMs: 0 });
    expect(await storedCart(page)).toBe(null);
  });
});

test.describe('klok loopt opnieuw bij elke wijziging', () => {
  test('cart-updated verjongt de stempel', async ({ page }) => {
    await loadWith(page, { cart: CART, ageMs: 47 * HOUR });
    const before = await page.evaluate(() => Number(localStorage.getItem('cart_saved_at')));

    await page.evaluate(() => window.dispatchEvent(new CustomEvent('cart-updated')));

    const after = await page.evaluate(() => Number(localStorage.getItem('cart_saved_at')));
    expect(after).toBeGreaterThan(before);
    expect(await storedCart(page)).toBe(CART);
  });

  test('cart-updated op een leeggemaakt mandje laat geen wees-stempel achter', async ({ page }) => {
    await loadWith(page, { cart: CART, ageMs: 0 });
    await page.evaluate(() => {
      localStorage.setItem('cart', '[]');
      window.dispatchEvent(new CustomEvent('cart-updated'));
    });
    expect(await page.evaluate(() => localStorage.getItem('cart_saved_at'))).toBe(null);
  });
});

test.describe('open order uit Mollie houdt het mandje vast (checkout-post punt 5)', () => {
  const DAG = 24 * HOUR;
  const open = (leeftijd) => JSON.stringify({ token: '11111111-2222-4333-8444-555555555555', tijd: Date.now() - leeftijd });

  test('mandje van vorige week met open order blijft, open order ook', async ({ page }) => {
    const OPEN = open(7 * DAG);
    await page.evaluate((o) => localStorage.setItem('open_order', o), OPEN);
    await loadWith(page, { cart: CART, ageMs: 7 * 24 * HOUR });
    expect(await storedCart(page)).toBe(CART);
    expect(await page.evaluate(() => localStorage.getItem('open_order'))).toBe(OPEN);
  });

  test('open order ouder dan 30 dagen houdt het mandje niet meer vast', async ({ page }) => {
    await page.evaluate((o) => localStorage.setItem('open_order', o), open(31 * DAG));
    await loadWith(page, { cart: CART, ageMs: 31 * DAG });
    expect(await storedCart(page)).toBe(null);
  });

  test('zonder open order verloopt het gewoon', async ({ page }) => {
    await loadWith(page, { cart: CART, ageMs: 49 * HOUR });
    expect(await storedCart(page)).toBe(null);
  });
});

test.describe('zonderBetaald: alleen het betaalde eraf (checkout-post punt 5)', () => {
  async function reken(page, huidig, betaald) {
    await page.addScriptTag({ url: SCRIPT });
    return page.evaluate(([h, b]) => window.CartExpiry.zonderBetaald(JSON.stringify(h), JSON.stringify(b)), [huidig, betaald]);
  }

  test('erbij gekomen regel en extra stuks blijven, betaalde gaan eraf', async ({ page }) => {
    const rest = await reken(page,
      [{ product_id: 1, quantity: 3 }, { product_id: 2, quantity: 1 }, { cart_key: '1:opt', product_id: 1, quantity: 1 }],
      [{ product_id: 1, quantity: 2 }, { cart_key: '1:opt', product_id: 1, quantity: 1 }]);
    expect(JSON.parse(rest)).toEqual([{ product_id: 1, quantity: 1 }, { product_id: 2, quantity: 1 }]);
  });

  test('alles betaald: niets over', async ({ page }) => {
    expect(await reken(page, [{ product_id: 1, quantity: 2 }], [{ product_id: 1, quantity: 2 }])).toBe(null);
  });
});
