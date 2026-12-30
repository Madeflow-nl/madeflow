// Boekingen gaan los (docs/features/boeking-product.md, static/js/webshop/boeking-los.js).
//
// addToCart in products-page.js voegt een boeking niet toe aan een mandje met
// andere producten (en andersom), maar stuurt het event `boeking-los-melding`.
// De component `boekingLos` vervangt op verzoek het mandje door alleen dat item.

const { test, expect } = require('@playwright/test');

const BROOD = { cart_key: '26:', product_id: 26, name: 'Brood', price: '4.50', quantity: 1 };

async function boot(page) {
  await page.goto('/');
  await page.evaluate(() => {
    localStorage.clear();
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
    window.__events = [];
    window.addEventListener('boeking-los-melding', (e) => window.__events.push(e.detail));
  });
  await page.addScriptTag({ url: '/static/js/webshop/boeking-los.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

function add(page, product, cart) {
  return page.evaluate(({ product, cart }) => {
    localStorage.setItem('cart', JSON.stringify(cart));
    const shop = window.__factories.webshop();
    shop.loadCartQuantities = () => {};
    shop.showToast = () => {};
    shop.addToCart(product, 1);
    return {
      cart: JSON.parse(localStorage.getItem('cart') || '[]'),
      events: window.__events.splice(0),
    };
  }, { product, cart });
}

const WORKSHOP = { id: 389, name: 'Workshop', price: '495.00', is_boeking: true, vat_slug: 'laag' };
const KRENT = { id: 27, name: 'Krent', price: '3.00', is_boeking: false, vat_slug: 'laag' };

test('mengt: pure regel', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(() => ({
    leeg: BoekingLos.mengt([], { cart_key: '1:', is_boeking: true }),
    broodBijBrood: BoekingLos.mengt([{ cart_key: '2:' }], { cart_key: '3:', is_boeking: false }),
    boekingBijBrood: BoekingLos.mengt([{ cart_key: '2:' }], { cart_key: '1:', is_boeking: true }),
    broodBijBoeking: BoekingLos.mengt([{ cart_key: '1:', is_boeking: true }], { cart_key: '2:' }),
    zelfdeBoeking: BoekingLos.mengt([{ cart_key: '1:', is_boeking: true }], { cart_key: '1:', is_boeking: true }),
  }));
  expect(r).toEqual({
    leeg: false, broodBijBrood: false, boekingBijBrood: true, broodBijBoeking: true, zelfdeBoeking: false,
  });
});

test('workshop bij brood: niets toegevoegd, melding', async ({ page }) => {
  await boot(page);
  const r = await add(page, WORKSHOP, [BROOD]);
  expect(r.cart).toEqual([BROOD]);
  expect(r.events.length).toBe(1);
  expect(r.events[0].item.product_id).toBe(389);
  expect(r.events[0].item.is_boeking).toBe(true);
});

test('brood bij workshop: niets toegevoegd, melding', async ({ page }) => {
  await boot(page);
  const workshopItem = { cart_key: '389:', product_id: 389, quantity: 1, is_boeking: true };
  const r = await add(page, KRENT, [workshopItem]);
  expect(r.cart).toEqual([workshopItem]);
  expect(r.events.length).toBe(1);
});

test('workshop in leeg mandje: gewoon toegevoegd, met is_boeking', async ({ page }) => {
  await boot(page);
  const r = await add(page, WORKSHOP, []);
  expect(r.events.length).toBe(0);
  expect(r.cart.length).toBe(1);
  expect(r.cart[0].is_boeking).toBe(true);
});

test('zelfde workshop nog eens: telt niet op', async ({ page }) => {
  await boot(page);
  const first = await add(page, WORKSHOP, []);
  const r = await add(page, WORKSHOP, first.cart);
  expect(r.events.length).toBe(0);
  expect(r.cart.length).toBe(1);
  expect(r.cart[0].quantity).toBe(1);
});

test('brood bij brood: ongewijzigd gedrag', async ({ page }) => {
  await boot(page);
  const r = await add(page, KRENT, [BROOD]);
  expect(r.events.length).toBe(0);
  expect(r.cart.length).toBe(2);
});

test('melding: "Mandje legen en toevoegen" vervangt het mandje door alleen het item', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate((brood) => {
    localStorage.setItem('cart', JSON.stringify([{ cart_key: '389:', product_id: 389, quantity: 1, is_boeking: true }]));
    const c = window.__factories.boekingLos();
    c.show({ item: brood });
    const label = c.primaryLabel;
    let updated = false;
    window.addEventListener('cart-updated', () => { updated = true; });
    c.legenEnToevoegen();
    return { label, cart: JSON.parse(localStorage.getItem('cart')), updated, open: !!c.item };
  }, BROOD);
  expect(r.label).toBe('Mandje legen en toevoegen');
  expect(r.cart).toEqual([BROOD]);
  expect(r.updated).toBe(true);
  expect(r.open).toBe(false);
});

test('melding bij een boeking: knoptekst "Mandje legen en boeken"', async ({ page }) => {
  await boot(page);
  const label = await page.evaluate(() => {
    const c = window.__factories.boekingLos();
    c.show({ item: { cart_key: '389:', is_boeking: true } });
    return c.primaryLabel;
  });
  expect(label).toBe('Mandje legen en boeken');
});

test('teller op de kaart: + telt een boeking niet op, - haalt hem weg', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(() => {
    const item = { cart_key: '389:', product_id: 389, quantity: 1, is_boeking: true };
    localStorage.setItem('cart', JSON.stringify([item]));
    const shop = window.__factories.webshop();
    shop.loadCartQuantities = () => {};
    shop.getRemainingCapacity = () => 99;
    shop.updateCartQty(389, 1);
    const naPlus = JSON.parse(localStorage.getItem('cart'))[0].quantity;
    shop.updateCartQty(389, -1);
    return { naPlus, naMin: JSON.parse(localStorage.getItem('cart')).length };
  });
  expect(r).toEqual({ naPlus: 1, naMin: 0 });
});

test('boeklink magVervangen: leeg of alleen dezelfde boeking wel, iets anders niet', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(() => {
    const item = { product_id: 389, cart_key: '389:146' };
    return {
      leeg: BoekingLos.magVervangen([], item),
      zelfde: BoekingLos.magVervangen([{ product_id: 389, cart_key: '389:' }], item),
      anders: BoekingLos.magVervangen([{ product_id: 26, cart_key: '26:' }], item),
    };
  });
  expect(r).toEqual({ leeg: true, zelfde: true, anders: false });
});

test('boeklink met ander mandje: melding in plaats van vervangen', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(async (brood) => {
    localStorage.setItem('cart', JSON.stringify([brood]));
    document.body.insertAdjacentHTML('beforeend',
      '<script type="application/json" id="boek-item">{"product_id":389,"cart_key":"389:","is_boeking":true}</script>');
    const el = document.createElement('div');
    el.dataset.itemId = 'boek-item';
    const c = window.__factories.boekLink();
    c.$el = el;
    c.$nextTick = (fn) => fn();
    c.init();
    return { klaar: c.klaar, cart: JSON.parse(localStorage.getItem('cart')), events: window.__events.splice(0) };
  }, BROOD);
  expect(r.klaar).toBe(true);
  expect(r.cart).toEqual([BROOD]);
  expect(r.events.length).toBe(1);
  expect(r.events[0].item.product_id).toBe(389);
});

test('melding in de paginataal via django.gettext (49T038); zonder catalogus NL', async ({ page }) => {
  await boot(page);
  const r = await page.evaluate(() => {
    const nl = window.__factories.boekingLos();
    nl.show({ item: { cart_key: '26:', is_boeking: false } });
    const zonder = [nl.intro, nl.primaryLabel];
    const fr = {
      'In je mandje zit een workshop. Rond eerst die boeking af, of leeg je mandje om dit product toe te voegen.':
        'Votre panier contient un atelier.',
      'Mandje legen en toevoegen': 'Vider le panier et ajouter',
      'Mandje legen en boeken': 'Vider le panier et réserver',
    };
    window.django = { gettext: (s) => fr[s] || s };
    const c = window.__factories.boekingLos();
    c.show({ item: { cart_key: '26:', is_boeking: false } });
    const met = [c.intro, c.primaryLabel];
    c.show({ item: { cart_key: '389:', is_boeking: true } });
    met.push(c.primaryLabel);
    delete window.django;
    return { zonder, met };
  });
  expect(r.zonder).toEqual([
    'In je mandje zit een workshop. Rond eerst die boeking af, of leeg je mandje om dit product toe te voegen.',
    'Mandje legen en toevoegen',
  ]);
  expect(r.met).toEqual(['Votre panier contient un atelier.', 'Vider le panier et ajouter', 'Vider le panier et réserver']);
});
