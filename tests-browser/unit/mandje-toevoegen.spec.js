// Mandje-toevoegen: de gedeelde mandjesregel voor webshop en productpagina
// (docs/features/winkelpaginas.md, "Op het bestel-domein").
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/mandje-toevoegen.spec.js

const { test, expect } = require('@playwright/test');

async function boot(page, mandje) {
  await page.goto('/');
  await page.evaluate((m) => {
    localStorage.setItem('cart', JSON.stringify(m || []));
    window.__events = [];
    ['cart-updated', 'boeking-los-melding'].forEach((n) =>
      window.addEventListener(n, () => window.__events.push(n)));
  }, mandje);
  await page.addScriptTag({ url: '/static/js/webshop/boeking-los.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
}

const LENNOX = {
  id: 10, name: 'Lennox', price: '3.75', vat_slug: 'laag', image: '/g.jpg', image_small: '/k.jpg',
  variants: [{ id: 11, variant_name: '5 kg', price: '13.25', availability: { available: 4 } }],
};

function zet(page, product, variant, qty, opties, tekst, fee) {
  return page.evaluate(([p, v, q, o, t, f]) => {
    const item = MandjeToevoegen.regel(p, v, q, o, t, f);
    const uit = MandjeToevoegen.zet(item, q);
    return { uit, item, cart: JSON.parse(localStorage.getItem('cart')), events: window.__events };
  }, [product, variant || null, qty, opties || [], tekst || null, fee || 0]);
}

test('zak gaat erin met dezelfde velden als de webshop altijd schreef', async ({ page }) => {
  await boot(page);
  const r = await zet(page, LENNOX, LENNOX.variants[0], 2, [{ id: 5, name: 'Gesneden', price_adjustment: '0.50' }, { id: 2, name: 'Zak', price_adjustment: '0.25' }]);
  expect(r.uit).toBe('erin');
  expect(r.cart).toEqual([{
    cart_key: '11:2,5', product_id: 11, name: 'Lennox (5 kg)', price: '13.25', vat_slug: 'laag',
    image: '/k.jpg', quantity: 2, selected_option_ids: [2, 5],
    options_display: [{ name: 'Gesneden', price: '0.50' }, { name: 'Zak', price: '0.25' }],
    options_total: 0.75, custom_text: null, custom_text_fee: 0, max_available: 4,
    is_boeking: false, is_digitaal: false,
  }]);
  expect(r.events).toEqual(['cart-updated']);
});

test('zelfde regel telt op, andere tekst wordt een eigen regel', async ({ page }) => {
  await boot(page);
  await zet(page, LENNOX, null, 1);
  let r = await zet(page, LENNOX, null, 3);
  expect(r.cart.length).toBe(1);
  expect(r.cart[0].quantity).toBe(4);
  r = await zet(page, LENNOX, null, 1, [], 'Fijne dag', 1.5);
  expect(r.cart.length).toBe(2);
  expect(r.cart[1].cart_key).toBe('10:|t=Fijne%20dag');
});

test('recept telt niet op en blijft 1', async ({ page }) => {
  await boot(page);
  const recept = { id: 20, name: 'Masteluin, recept', price: '4.00', is_digitaal: true };
  await zet(page, recept, null, 3);
  const r = await zet(page, recept, null, 2);
  expect(r.cart.length).toBe(1);
  expect(r.cart[0].quantity).toBe(1);
});

test('boeking mengt niet: melding en het mandje blijft zoals het was', async ({ page }) => {
  const brood = { cart_key: '1:', product_id: 1, name: 'Brood', quantity: 1 };
  await boot(page, [brood]);
  const workshop = { id: 30, name: 'Workshop', price: '60', is_boeking: true };
  const r = await zet(page, workshop, null, 1);
  expect(r.uit).toBe('los');
  expect(r.cart).toEqual([brood]);
  expect(r.events).toEqual(['boeking-los-melding']);
});
