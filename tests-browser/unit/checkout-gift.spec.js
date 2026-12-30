// Cadeaucode in de checkout (static/js/webshop/checkout-gift-state.js).
// Borgt: deeplink uit het fragment en meteen uit de URL, serverquote als enige
// bron voor bedrag en knop, late respons herstelt geen oude korting, fout met
// invoerbehoud, EUR 0 zonder betaalkeuze, dubbelklik plaatst één order en een
// onzeker antwoord houdt dezelfde bestelsleutel (replay in plaats van tweede order).

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const QUOTE_FREE = {
  product: 'Broodje als cadeautje', image: '', valid_until: '2026-12-24',
  lines: [{ product_id: 9, name: 'Broodje als cadeautje', quantity: 1, total: '0.00', is_gift: true }],
  total: '0.00', fingerprint: 'f0',
};
const QUOTE_EXTRA = { ...QUOTE_FREE, total: '4.50', fingerprint: 'f1' };

async function loadModule(page, hash) {
  await page.goto('/' + (hash || ''));
  await page.addScriptTag({ url: '/static/js/webshop/checkout-gift-state.js' });
}

test('deeplink: token uit het fragment, fragment direct weg uit de URL', async ({ page }) => {
  await loadModule(page, '?x=1#cadeau=abc%3Adef');
  const r = await page.evaluate(() => {
    const store = CheckoutGift.createStore({ storage: null });
    return { booted: store.boot(), cred: store.credential, url: location.href };
  });
  expect(r.booted).toBe(true);
  expect(r.cred).toEqual({ gift_token: 'abc:def' });
  expect(r.url).not.toContain('cadeau');
  expect(r.url).toContain('?x=1');
});

test('toepassen: serverquote bepaalt bedrag, gratis en payload', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const calls = [];
    const store = CheckoutGift.createStore({
      storage: null,
      fetch: (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return Promise.resolve(new Response(JSON.stringify(quote))); },
    });
    store.input = '  ABCD-1234 ';
    await store.apply({ lines: [], fulfilment_type: 'pickup', pickup_location_id: 5 });
    return { calls, applied: store.applied, free: store.free, payload: store.payloadFields(), blocks: store.blocksOrder };
  }, QUOTE_FREE);
  expect(r.calls).toEqual([['/cadeau/prijs/', { lines: [], fulfilment_type: 'pickup', pickup_location_id: 5, gift_code: 'ABCD-1234' }]]);
  expect(r.applied).toBe(true);
  expect(r.free).toBe(true);
  expect(r.blocks).toBe(false);
  expect(r.payload).toEqual({ gift_code: 'ABCD-1234' });
});

test('race: een late oude quote herstelt geen achterhaald bedrag', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([free, extra]) => {
    const pending = [];
    const store = CheckoutGift.createStore({
      storage: null,
      fetch: () => new Promise((resolve) => pending.push(resolve)),
    });
    store.credential = { gift_code: 'X' };
    const first = store.requote({ lines: [] }, true);
    const second = store.requote({ lines: [{ product_id: 1, quantity: 1 }] }, true);
    await new Promise((res) => setTimeout(res, 0));
    pending[1](new Response(JSON.stringify(extra)));
    await second;
    pending[0](new Response(JSON.stringify(free)));
    await first;
    return { total: store.quote.total, free: store.free };
  }, [QUOTE_FREE, QUOTE_EXTRA]);
  expect(r.total).toBe('4.50');
  expect(r.free).toBe(false);
});

test('ongeldige code: recht weg, invoer blijft staan, melding van de server', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    const store = CheckoutGift.createStore({
      storage: null,
      fetch: () => Promise.resolve(new Response(JSON.stringify({ detail: 'Deze cadeaucode is al gebruikt.', reason: 'used' }), { status: 400 })),
    });
    store.input = 'OUDE-CODE';
    await store.apply({ lines: [] });
    return { active: store.active, input: store.input, error: store.error, payload: store.payloadFields() };
  });
  expect(r).toEqual({ active: false, input: 'OUDE-CODE', error: 'Deze cadeaucode is al gebruikt.', payload: {} });
});

test('vervallen cadeau buiten de checkout: regel weg, één melding, sluiten wist hem', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    const store = CheckoutGift.createStore({
      storage: null,
      fetch: () => Promise.resolve(new Response(JSON.stringify({ detail: 'Deze cadeaucode is al gebruikt.', reason: 'used' }), { status: 400 })),
    });
    store.boot('tok');
    await store.requote({ lines: [], fulfilment_type: 'pickup', pickup_location_id: null }, true);
    const dropped = { active: store.active, notice: store.notice };
    store.dismiss();
    return { dropped, after: store.notice, error: store.error };
  });
  expect(r.dropped).toEqual({ active: false, notice: 'Deze cadeaucode is al gebruikt.' });
  expect([r.after, r.error]).toEqual(['', '']);
});

test('netwerkfout is geen melding: het cadeau blijft in de mand', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    const store = CheckoutGift.createStore({ storage: null, fetch: () => Promise.reject(new Error('offline')) });
    store.boot('tok');
    await store.requote({ lines: [] }, true);
    store.dismiss();
    return { active: store.active, notice: store.notice, error: store.error };
  });
  expect(r.active).toBe(true);
  expect(r.notice).toBe('');
  expect(r.error).not.toBe('');
});

test('netwerkfout: cadeau blijft staan maar blokkeert bestellen tot een geldige quote', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    const store = CheckoutGift.createStore({ storage: null, fetch: () => Promise.reject(new Error('offline')) });
    store.input = 'CODE';
    await store.apply({ lines: [] });
    return { active: store.active, reason: store.reason, blocks: store.blocksOrder, applied: store.applied };
  });
  expect(r).toEqual({ active: true, reason: 'network', blocks: true, applied: false });
});

test('verwijderen wist ook de tabopslag; niets in localStorage', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    localStorage.clear();
    const store = CheckoutGift.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
    store.input = 'CODE';
    await store.apply({ lines: [] });
    const kept = sessionStorage.getItem('checkout_gift');
    store.remove();
    return { kept, after: sessionStorage.getItem('checkout_gift'), local: localStorage.length };
  }, QUOTE_FREE);
  expect(r.kept).toBe('{"gift_code":"CODE"}');
  expect(r.after).toBeNull();
  expect(r.local).toBe(0);
});

// --- Integratie met checkout() en mobileCartDrawer() onder echte Alpine ---

const CONFIG = {
  available_dates: [{ date: '2026-07-15' }], closed_dates: [],
  allowed_payment_methods: ['mollie', 'cod'],
  payment_method_labels: { mollie: 'Online betalen', cod: 'Afrekenen bij afhalen' },
  vat_rates: {}, minimum_order_amount: '10.00',
};

async function boot(page, { cart, hash, orderStatus = [201] }) {
  const posted = [];
  const quotes = [];
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));
  await page.route('**/cadeau/prijs/', (r) => {
    const body = JSON.parse(r.request().postData());
    quotes.push(body);
    r.fulfill({ json: body.lines.length ? QUOTE_EXTRA : QUOTE_FREE });
  });
  await page.route('**/api/orders/', async (r) => {
    posted.push(JSON.parse(r.request().postData()));
    const status = orderStatus[Math.min(posted.length - 1, orderStatus.length - 1)];
    await new Promise((res) => setTimeout(res, 100));
    if (status >= 500) return r.fulfill({ status, body: '<h1>fout</h1>', contentType: 'text/html' });
    return r.fulfill({ status, json: { tracking_token: '' } });
  });
  await page.goto('/' + (hash || ''));
  await page.evaluate((c) => { localStorage.clear(); sessionStorage.clear(); localStorage.setItem('cart', JSON.stringify(c)); }, cart);
  await page.evaluate(() => {
    document.body.innerHTML =
      '<div id="form" x-data="checkout(\'pickup_only\', {}, false)" @payment-method-changed.window="paymentMethod = $event.detail.method"></div>' +
      '<div id="bar" x-data="mobileCartDrawer(\'pickup_only\')" @payment-method-changed.window="paymentMethod = $event.detail.method"' +
      ' @payment-methods-list-updated.window="paymentMethods = $event.detail.methods; paymentConfigLoaded = !!$event.detail.loaded"' +
      ' @submitting-changed.window="submitting = $event.detail.submitting"></div>';
  });
  for (const f of ['calendar-utils', 'cart-availability', 'checkout-open-order', 'checkout-gift-state', 'checkout-payment-label', 'checkout-drawer']) {
    await page.addScriptTag({ url: `/static/js/webshop/${f}.js` });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#form'))
    && Alpine.$data(document.querySelector('#form')).paymentConfigLoaded && Alpine.$data(document.querySelector('#bar')));
  await page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    form.customerName = 'Sam'; form.customerEmail = 'sam@example.com'; form.customerPhone = '0612345678';
    form.selectedLocationId = 5; form.selectedDate = '2026-07-15';
  });
  await page.waitForTimeout(600);
  return { posted, quotes };
}

const state = () => {
  const form = Alpine.$data(document.querySelector('#form'));
  const bar = Alpine.$data(document.querySelector('#bar'));
  return {
    formLabel: form.payButtonLabel, barLabel: bar.ctaLabel, formTotal: form.totalAmount,
    barTotal: bar.displayTotal, count: bar.itemCount, below: form.belowMinimum, noPay: bar.noPaymentMethods,
  };
};

test('alleen cadeau via deeplink: lege mand blijft, EUR 0, bestelknop, één order zonder betaalwijze', async ({ page }) => {
  const { posted, quotes } = await boot(page, { cart: [], hash: '#cadeau=tok123' });
  expect(page.url()).not.toContain('cadeau');
  expect(quotes[0].gift_token).toBe('tok123');
  expect(await page.evaluate(state)).toEqual({
    formLabel: 'Bestel mijn cadeaubroodje', barLabel: 'Bestel mijn cadeaubroodje', formTotal: 0,
    barTotal: 0, count: 1, below: false, noPay: false,
  });
  await page.evaluate(() => {
    const bar = Alpine.$data(document.querySelector('#bar'));
    bar.openPaymentSheet();
    bar.openPaymentSheet();
  });
  await page.waitForTimeout(400);
  expect(posted.length).toBe(1);
  expect(posted[0].payment_method).toBe('');
  expect(posted[0].gift_token).toBe('tok123');
  expect(posted[0].lines).toEqual([]);
  expect(await page.evaluate(() => sessionStorage.getItem('checkout_gift'))).toBeNull();
});

test('cadeau plus extra: gewone betaalknop, bedrag uit de quote, zelfde in onderbalk', async ({ page }) => {
  const { quotes } = await boot(page, { cart: [{ product_id: 1, quantity: 1, price: '4.50', cart_key: '1' }], hash: '#cadeau=tok' });
  expect(quotes.at(-1).lines).toEqual([{ product_id: 1, quantity: 1, selected_option_ids: [], custom_text: null }]);
  const s = await page.evaluate(state);
  expect(s.formTotal).toBe(4.5);
  expect(s.barTotal).toBe(4.5);
  expect(s.count).toBe(2);
  expect(s.formLabel).toBe('Kies betaalwijze');
  expect(s.barLabel).toBe('Online betalen');
  expect(s.below).toBe(false); // cadeauorder vrijgesteld van minimum (10,00)
});

test('mandjewijziging vraagt opnieuw een quote, geen verzoek per toets', async ({ page }) => {
  const { quotes } = await boot(page, { cart: [{ product_id: 1, quantity: 1, price: '4.50', cart_key: '1' }], hash: '#cadeau=tok' });
  const before = quotes.length;
  await page.evaluate(() => Alpine.$data(document.querySelector('#form')).updateQuantity('1', 1));
  await page.waitForTimeout(700);
  expect(quotes.length).toBe(before + 1);
  expect(quotes.at(-1).lines[0].quantity).toBe(2);
});

test('onzeker antwoord (5xx) houdt dezelfde bestelsleutel; zeker antwoord niet', async ({ page }) => {
  const { posted } = await boot(page, { cart: [], hash: '#cadeau=tok', orderStatus: [502, 400, 201] });
  const submit = () => page.evaluate(() => Alpine.$data(document.querySelector('#form')).submitOrder());
  await submit();
  await submit();
  await submit();
  expect(posted.length).toBe(3);
  expect(posted[1].idempotency_key).toBe(posted[0].idempotency_key);
  expect(posted[2].idempotency_key).not.toBe(posted[1].idempotency_key);
});

test('zonder cadeau: lege mand gaat nog steeds terug naar de winkel', async ({ page }) => {
  await page.route('**/api/**', (r) => r.fulfill({ json: [] }));
  await page.goto('/?start=1');
  await page.evaluate(() => { localStorage.clear(); sessionStorage.clear(); });
  await page.evaluate(() => { document.body.innerHTML = '<div id="form" x-data="checkout(\'\', {}, false)"></div>'; });
  for (const f of ['calendar-utils', 'cart-availability', 'checkout-gift-state', 'checkout-payment-label']) {
    await page.addScriptTag({ url: `/static/js/webshop/${f}.js` });
  }
  await loadCheckoutScripts(page);
  const nav = page.waitForURL((u) => u.pathname === '/' && !u.search);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await nav;
});

// --- Voorinvulling uit de persoonlijke maillink (alleen token, alleen lege velden) ---

const CONTACT = { email: 'sam@example.com', first_name: 'Sam' };

test('store: contact alleen bij token, één keer, nooit in quote of opslag', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([quote, contact]) => {
    sessionStorage.clear(); localStorage.clear();
    const reply = () => Promise.resolve(new Response(JSON.stringify({ ...quote, contact })));
    const byToken = CheckoutGift.createStore({ fetch: reply });
    byToken.credential = { gift_token: 'tok' };
    await byToken.requote({ lines: [] }, true);
    const first = byToken.takeContact();
    await byToken.requote({ lines: [{ product_id: 1, quantity: 1 }] }, true);
    const second = byToken.takeContact();
    const byCode = CheckoutGift.createStore({ storage: null, fetch: reply });
    byCode.credential = { gift_code: 'ABCD' };
    await byCode.requote({ lines: [] }, true);
    return {
      first, second, code: byCode.takeContact(), quoteHas: 'contact' in byToken.quote,
      stored: JSON.stringify(sessionStorage) + JSON.stringify(localStorage),
    };
  }, [QUOTE_FREE, CONTACT]);
  expect(r.first).toEqual(CONTACT);
  expect(r.second).toBeNull();
  expect(r.code).toBeNull();
  expect(r.quoteHas).toBe(false);
  expect(r.stored).not.toContain('sam@example.com');
  expect(r.stored).not.toContain('Sam');
});

async function bootPrefill(page, fill) {
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));
  let release;
  const gate = new Promise((res) => { release = res; });
  await page.route('**/cadeau/prijs/', async (r) => { await gate; r.fulfill({ json: { ...QUOTE_FREE, contact: CONTACT } }); });
  await page.goto('/#cadeau=tok');
  await page.evaluate(() => { localStorage.clear(); sessionStorage.clear(); localStorage.setItem('cart', '[]'); });
  await page.evaluate((initial) => {
    document.body.innerHTML = `<div id="form" x-data='checkout("pickup_only", ${JSON.stringify(initial)}, false)'></div>`;
  }, fill.initial || {});
  for (const f of ['calendar-utils', 'cart-availability', 'checkout-gift-state', 'checkout-payment-label']) {
    await page.addScriptTag({ url: `/static/js/webshop/${f}.js` });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#form')));
  if (fill.typed) {
    await page.evaluate((typed) => Object.assign(Alpine.$data(document.querySelector('#form')), typed), fill.typed);
  }
  release();
  await page.waitForFunction(() => Alpine.store('gift').applied);
  await page.waitForTimeout(50);
  return page.evaluate(() => {
    const form = Alpine.$data(document.querySelector('#form'));
    return { name: form.customerName, email: form.customerEmail, stored: JSON.stringify(sessionStorage) + JSON.stringify(localStorage) };
  });
}

test('checkout: maillink vult lege naam en e-mail vooraf in, alleen in de velden', async ({ page }) => {
  const r = await bootPrefill(page, {});
  expect(r.name).toBe('Sam');
  expect(r.email).toBe('sam@example.com');
  expect(r.stored).not.toContain('sam@example.com');
});

test('checkout: zelf ingevulde velden blijven staan', async ({ page }) => {
  const r = await bootPrefill(page, { typed: { customerName: 'Bo', customerEmail: 'bo@example.com' } });
  expect(r.name).toBe('Bo');
  expect(r.email).toBe('bo@example.com');
});

test('checkout: accountgegevens blijven staan, alleen een leeg veld wordt aangevuld', async ({ page }) => {
  const r = await bootPrefill(page, { initial: { customer_email: 'account@example.com' } });
  expect(r.email).toBe('account@example.com');
  expect(r.name).toBe('Sam');
});
