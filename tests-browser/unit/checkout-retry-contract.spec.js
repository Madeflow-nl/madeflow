// Echte Alpine-checkout en TurnstileRetry, uitsluitend lokale gemockte HTTP-antwoorden.
const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const TOKEN = '11111111-2222-4333-8444-555555555555';
const CART = [{ product_id: 1, quantity: 1, price: '3.95', name: 'Brood' }];
const CONFIG = {
  available_dates: [{ date: '2026-07-15' }], closed_dates: [], vat_rates: {},
  allowed_payment_methods: ['cod', 'mollie'],
  payment_method_labels: { cod: 'Bij afhalen', mollie: 'Online betalen' },
};
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}
async function boot(page, options = {}) {
  const posted = [];
  await page.route('**/api/checkout-config/**', async (r) => {
    if (options.configGate) await options.configGate.promise;
    return r.fulfill({ json: CONFIG });
  });
  await page.route('**/api/checkout-config/slots/**', (r) => r.fulfill({ json: [{ start: '08:00', end: '10:00' }] }));
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [{ id: 5, name: 'Winkel', excluded_payment_methods: [] }] }));
  await page.route('**/api/orders/', (r) => {
    posted.push(r.request().postDataJSON());
    return options.answer ? options.answer(r, posted) : r.fulfill({ status: 400, json: { error: 'Geweigerd' } });
  });
  await page.route('**/cadeau/prijs/', async (r) => {
    if (options.giftGate) await options.giftGate.promise;
    return r.fulfill({ json: { product: 'Cadeau', lines: [], total: '0.00', fingerprint: 'f0' } });
  });
  await page.route('**/bevestiging/**', (r) => r.fulfill({ contentType: 'text/html', body: 'Bevestiging' }));
  await page.route('**/betaling-test/', (r) => r.fulfill({ contentType: 'text/html', body: 'Betalen' }));
  await page.goto('/' + (options.giftGate ? '#cadeau=tok' : ''));
  await page.evaluate((cart) => {
    localStorage.clear(); sessionStorage.clear();
    localStorage.setItem('cart', JSON.stringify(cart));
    document.body.innerHTML = '<div id="form" x-data="checkout(\'pickup_only\', {}, false)"></div>';
  }, CART);
  for (const file of ['calendar-utils.js', 'cart-availability.js', 'checkout-gift-state.js', 'checkout-open-order.js']) {
    await page.addScriptTag({ url: '/static/js/webshop/' + file });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#form'))._idempotencyKey);
  if (!options.configGate) await page.waitForFunction(() => Alpine.$data(document.querySelector('#form')).paymentConfigLoaded);
  await page.evaluate((method) => {
    const d = Alpine.$data(document.querySelector('#form'));
    Object.assign(d, { customerName: 'Sam', customerEmail: 'sam@example.com', customerPhone: '0612345678',
      selectedLocationId: 5, selectedDate: '2026-07-15', selectedSlot: '08:00', paymentMethod: method || 'cod' });
    d._startSlotHeartbeat();
    // Observeer bestaande stoppen; de echte methodes blijven lopen.
    for (const name of ['_stopSlotHeartbeat', '_stopDoughHeartbeat']) {
      const original = d[name];
      d[name] = function () { original.call(this); localStorage.setItem(name, 'stopped'); };
    }
    Alpine.store('promoLink', { inCart: true, clear() { localStorage.setItem('promo-cleared', 'yes'); } });
  }, options.method);
  return posted;
}
const submit = (page) => page.evaluate(() => Alpine.$data(document.querySelector('#form')).submitOrder());
const state = (page) => page.evaluate(() => {
  const d = Alpine.$data(document.querySelector('#form'));
  return { key: d._idempotencyKey, error: d.error, submitting: d.submitting, errors: d.errors,
    cart: localStorage.getItem('cart'), open: localStorage.getItem('open_order'),
    slot: !!d._slotHeartbeat, dough: !!d._doughHeartbeat, promo: localStorage.getItem('promo-cleared') };
});

test('onvoltooide configuratie blokkeert submit zonder de sleutel te wijzigen', async ({ page }) => {
  const gate = deferred();
  const posted = await boot(page, { configGate: gate });
  const before = await state(page);
  await submit(page);
  expect(posted).toEqual([]);
  expect((await state(page)).key).toBe(before.key);
  gate.resolve();
});

test('lopende cadeauquote blokkeert de echte submit', async ({ page }) => {
  const gate = deferred();
  const posted = await boot(page, { giftGate: gate });
  await page.waitForFunction(() => Alpine.$data(document.querySelector('#form')).giftBusy);
  await submit(page);
  expect(posted).toEqual([]);
  gate.resolve();
  await page.waitForFunction(() => !Alpine.$data(document.querySelector('#form')).giftBusy);
  await submit(page);
  expect(posted).toHaveLength(1);
  expect(posted[0].gift_token).toBe('tok');
});

test('dubbel klikken terwijl het antwoord wacht verstuurt precies eenmaal', async ({ page }) => {
  const gate = deferred();
  const posted = await boot(page, { answer: async (r) => {
    await gate.promise; return r.fulfill({ status: 400, json: { error: 'Geweigerd' } });
  } });
  const pending = submit(page);
  await expect.poll(() => posted.length).toBe(1);
  await submit(page);
  expect(posted).toHaveLength(1);
  expect((await state(page)).submitting).toBe(true);
  gate.resolve(); await pending;
  expect((await state(page)).submitting).toBe(false);
});

for (const failure of ['4xx', '5xx-html', 'verbinding-afgebroken']) {
  test(failure + ': retry bewaart mandje en reserveringen, sleutel volgt antwoordzekerheid', async ({ page }) => {
    const posted = await boot(page, { answer: (r) => failure === 'verbinding-afgebroken' ? r.abort('failed')
      : failure === '5xx-html' ? r.fulfill({ status: 503, contentType: 'text/html', body: '<h1>Fout</h1>' })
        : r.fulfill({ status: 400, json: { customer_email: ['Ongeldig adres'] } }) });
    const before = await state(page);
    await submit(page);
    const after = await state(page);
    expect(after.cart).toBe(before.cart);
    expect(after.slot && after.dough).toBe(true);
    expect(after.promo).toBeNull();
    expect(after.submitting).toBe(false);
    if (failure === '4xx') {
      expect(after.key).not.toBe(before.key);
      expect(after.errors.customerEmail).toBe('Ongeldig adres');
    } else {
      expect(after.key).toBe(before.key);
      expect(after.error).toContain('We weten niet zeker');
    }
    await submit(page);
    expect(posted).toHaveLength(2);
    expect(posted[1].idempotency_key).toBe(after.key);
  });
}

test('acceptatie met verloren response: retry gebruikt dezelfde order in de serverfixture', async ({ page }) => {
  const accepted = new Map();
  const posted = await boot(page, { answer: (r, calls) => {
    const key = calls[calls.length - 1].idempotency_key;
    if (!accepted.has(key)) accepted.set(key, { order_id: 123, total: '3.95' });
    return calls.length === 1 ? r.abort('failed') : r.fulfill({ status: 200, json: accepted.get(key) });
  } });
  await submit(page); await submit(page);
  expect(posted).toHaveLength(2);
  expect(posted[0].idempotency_key).toBe(posted[1].idempotency_key);
  expect(accepted.size).toBe(1);
  const after = await state(page);
  expect(after.slot || after.dough).toBe(false);
  expect(after.cart).toBeNull();
  expect(after.promo).toBe('yes');
  expect(await page.evaluate(() => Alpine.$data(document.querySelector('#form')).orderResult.order_id)).toBe(123);
});

for (const outcome of ['cod', 'betaallink', 'providerfout']) {
  test(outcome + ': stops en mandje-afhandeling vinden vóór de redirect plaats', async ({ page }) => {
    await boot(page, { method: outcome === 'cod' ? 'cod' : 'mollie', answer: (r) => r.fulfill({ status: 201, json: {
      tracking_token: TOKEN, ...(outcome === 'betaallink' ? { checkout_url: '/betaling-test/' } : {}),
      ...(outcome === 'providerfout' ? { payment_error: 'Betaling kon niet worden gestart.' } : {}),
    } }) });
    await submit(page).catch((error) => { if (!error.message.includes('Execution context was destroyed')) throw error; });
    await expect(page).toHaveURL(new RegExp(outcome === 'betaallink' ? '/betaling-test/$' : '/bevestiging/' + TOKEN + '/$'));
    const saved = await page.evaluate(() => ({ cart: localStorage.getItem('cart'), open: localStorage.getItem('open_order'),
      slot: localStorage.getItem('_stopSlotHeartbeat'), dough: localStorage.getItem('_stopDoughHeartbeat'),
      promo: localStorage.getItem('promo-cleared') }));
    expect(saved.slot).toBe('stopped'); expect(saved.dough).toBe('stopped'); expect(saved.promo).toBe('yes');
    if (outcome !== 'betaallink') { expect(saved.cart).toBeNull(); expect(saved.open).toBeNull(); }
    else { expect(saved.cart).toContain('Brood'); expect(JSON.parse(saved.open).token).toBe(TOKEN); }
  });
}

test('UUID-fallback werkt bij initialisatie en een geweigerde retry', async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(crypto, 'randomUUID', { value: undefined }));
  await boot(page);
  const before = (await state(page)).key;
  await submit(page);
  const after = (await state(page)).key;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  expect(before).toMatch(uuid); expect(after).toMatch(uuid); expect(after).not.toBe(before);
});

test('bestaande rand: onleesbare 201-body vernieuwt de sleutel al na de headers', async ({ page }) => {
  await boot(page, { answer: (r) => r.fulfill({ status: 201, contentType: 'application/json', body: '{"order_id":' }) });
  const before = await state(page);
  await submit(page);
  const after = await state(page);
  expect(after.key).not.toBe(before.key);
  expect(after.cart).toBe(before.cart);
  expect(after.slot && after.dough).toBe(true);
});


test('servervelden en geneste incassotoestemming houden markering, labels en volgorde', async ({ page }) => {
  await boot(page, { answer: (r) => r.fulfill({ status: 400, json: {
    customer_email: ['Ongeldig', 'Nogmaals'], pickup_date: 'Gesloten', payment_method: ['Niet beschikbaar'],
    recurring_intent: { direct_debit_consent: ['Toestemming nodig'], frequency: ['Onbekend ritme'] },
    onbekend: 0,
  } }) });
  await page.evaluate(() => { Alpine.$data(document.querySelector('#form')).recurring = {}; });
  await submit(page);
  const result = await page.evaluate(() => {
    const d = Alpine.$data(document.querySelector('#form'));
    return { errors: d.errors, touched: d.touched, consent: d.recurring.consentError, error: d.error };
  });
  expect(result.errors.customerEmail).toBe('Ongeldig, Nogmaals');
  expect(result.errors.selectedDate).toBe('Gesloten');
  expect(result.touched.customerEmail && result.touched.selectedDate).toBe(true);
  expect(result.consent).toBe('Toestemming nodig');
  expect(result.error).toBe('E-mailadres: Ongeldig, Nogmaals. Afhaaldatum: Gesloten. Betaalwijze: Niet beschikbaar. Toestemming nodig. Onbekend ritme. onbekend: 0');
});

for (const [body, message] of [
  [{ error: 'Eerste', detail: 'Tweede', customer_email: ['Veld'] }, 'Eerste'],
  [{ detail: 'Tweede', customer_email: ['Veld'] }, 'Tweede'],
  [{}, 'Er ging iets mis bij het plaatsen van je bestelling'],
]) {
  test('algemene fout behoudt voorrang: ' + message, async ({ page }) => {
    await boot(page, { answer: (r) => r.fulfill({ status: 400, json: body }) });
    await submit(page);
    expect((await state(page)).error).toBe(message);
    expect((await state(page)).errors.customerEmail).toBeUndefined();
  });
}

for (const handledAt of [0, 1, 2, -1]) {
  test('bestaande fouthelpers stoppen in volgorde bij index ' + handledAt, async ({ page }) => {
    await boot(page);
    await page.evaluate((handledAt) => {
      const d = Alpine.$data(document.querySelector('#form'));
      window.handlerCalls = [];
      ['handleVerzendFout', 'handleAdresFout', 'toonWeigering'].forEach((name, index) => {
        d[name] = (data) => { window.handlerCalls.push({ name, data }); return index === handledAt; };
      });
    }, handledAt);
    const before = await state(page);
    await submit(page);
    const calls = await page.evaluate(() => window.handlerCalls);
    expect(calls.map(c => c.name)).toEqual(['handleVerzendFout', 'handleAdresFout', 'toonWeigering'].slice(0, handledAt < 0 ? 3 : handledAt + 1));
    expect(calls.every(c => c.data.error === 'Geweigerd')).toBe(true);
    const after = await state(page);
    expect(after.error).toBe(handledAt < 0 ? 'Geweigerd' : '');
    expect(after.key).not.toBe(before.key);
    expect(after.cart).toBe(before.cart);
    expect(after.slot && after.dough).toBe(true);
  });
}
