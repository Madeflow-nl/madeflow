// Kortingscode in de checkout (static/js/webshop/checkout-promo-state.js, COMMIT_08 actiekorting).
// Borgt: het totaal zakt alleen met het bedrag dat de server gaf en alleen als `applies`;
// sats geldt alleen bij bitcoin (grijze regel, niet in de order); koers onbekend is een
// melding; een wissel van betaalmethode vraagt bij sats precies één nieuwe quote; een late
// respons van de oude methode wordt genegeerd.

const { test, expect } = require('@playwright/test');

const EURO = { status: 'toegepast', message: 'EURO toegepast: € 2,10 korting', code: 'EURO',
  kind: 'eur', discount: '2.10', discount_sats: null, applies: true, threshold: '0.00', shortfall: '0.00' };
const PCT = { ...EURO, code: 'PROCENT', kind: 'pct', discount: '1.87', message: 'PROCENT toegepast: € 1,87 korting' };
const SATS = { ...EURO, code: 'NODERUNNERS', kind: 'sats', discount: '1.87', discount_sats: 2100,
  message: 'NODERUNNERS toegepast: € 1,87 korting (2100 sats)' };
const SATS_OTHER = { ...SATS, status: 'andere_betaalmethode', discount: '0.00', applies: false,
  message: 'Geldt bij betalen met bitcoin.' };
const SATS_RATE = { ...SATS_OTHER, status: 'koers_onbekend',
  message: 'Bitcoin-korting is nu niet beschikbaar, probeer het later.' };
const CAPPED = { ...EURO, discount: '37.40' };

async function loadModule(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-promo-state.js' });
}

test('euro en procent: totaal min het serverbedrag, code mee in de order', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quotes) => {
    const out = [];
    for (const quote of quotes) {
      const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
      store.context = { lines: [{ product_id: 1, quantity: 2 }] };
      store.input = quote.code;
      await store.apply();
      out.push({ held: store.held, discount: store.discountAmount, payload: store.payloadFields(),
        gratis: store.gratisLines(), tone: store.tone, sats: store.discountSats });
    }
    return out;
  }, [EURO, PCT]);
  expect(r[0]).toEqual({ held: true, discount: 2.1, payload: { promo_code: 'EURO' }, gratis: [], tone: 'ok', sats: null });
  expect(r[1].discount).toBe(1.87);
});

test('sats met bitcoin: korting en de betaalmethode in de quote', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const calls = [];
    const store = CheckoutPromo.createStore({
      fetch: (url, opts) => { calls.push(JSON.parse(opts.body)); return Promise.resolve(new Response(JSON.stringify(quote))); },
    });
    store.paymentMethod = 'bitcoin';
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'noderunners';
    await store.apply();
    return { body: calls[0], discount: store.discountAmount, sats: store.discountSats, payload: store.payloadFields() };
  }, SATS);
  expect(r.body).toEqual({ code: 'NODERUNNERS', lines: [{ product_id: 1, quantity: 1 }], payment_method: 'bitcoin' });
  expect(r.discount).toBe(1.87);
  expect(r.sats).toBe(2100);
  expect(r.payload).toEqual({ promo_code: 'NODERUNNERS' });
});

test('sats met een andere methode: grijze regel, telt niet mee, niet in de order', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
    store.paymentMethod = 'mollie';
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'NODERUNNERS';
    await store.apply();
    return { held: store.held, other: store.otherMethod, applied: store.applied, discount: store.discountAmount,
      payload: store.payloadFields(), tone: store.tone, message: store.message, code: store.code, error: store.error };
  }, SATS_OTHER);
  expect(r).toEqual({ held: true, other: true, applied: false, discount: 0, payload: {}, tone: '',
    message: 'Geldt bij betalen met bitcoin.', code: 'NODERUNNERS', error: '' });
});

test('server zegt applies=false: geen korting, ook als er een bedrag staat', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'EURO';
    await store.apply();
    return store.discountAmount;
  }, { ...EURO, applies: false });
  expect(r).toBe(0);
});

test('koers onbekend: melding, code blijft, niets in de order; korting = productbedrag', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([rate, capped]) => {
    const a = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(rate))) });
    a.paymentMethod = 'bitcoin';
    a.context = { lines: [{ product_id: 1, quantity: 1 }] };
    a.input = 'NODERUNNERS';
    await a.apply();
    const b = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(capped))) });
    b.context = { lines: [{ product_id: 1, quantity: 1 }] };
    b.input = 'EURO';
    await b.apply();
    return { a: { error: a.error, code: a.code, payload: a.payloadFields(), discount: a.discountAmount, tone: a.tone },
      b: b.discountAmount };
  }, [SATS_RATE, CAPPED]);
  expect(r.a).toEqual({ error: SATS_RATE.message, code: 'NODERUNNERS', payload: {}, discount: 0, tone: 'fout' });
  expect(r.b).toBe(37.4);
});

test('wisselen van methode: bij sats precies één nieuwe quote, oude respons genegeerd', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([other, sats, euro]) => {
    const pending = [];
    const bodies = [];
    const store = CheckoutPromo.createStore({
      fetch: (url, opts) => { bodies.push(JSON.parse(opts.body)); return new Promise((res) => pending.push(res)); },
    });
    store.paymentMethod = 'mollie';
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'NODERUNNERS';
    const first = store.apply();
    await new Promise((res) => setTimeout(res, 0));
    pending[0](new Response(JSON.stringify(other)));
    await first;
    const second = store.setPaymentMethod('bitcoin');
    store.setPaymentMethod('bitcoin');  // zelfde methode: geen extra verzoek
    await new Promise((res) => setTimeout(res, 0));
    const third = store.setPaymentMethod('mollie');
    await new Promise((res) => setTimeout(res, 0));
    pending[2](new Response(JSON.stringify(other)));
    await third;
    pending[1](new Response(JSON.stringify(sats)));  // late respons van de bitcoin-quote
    await second;
    const afterSwitch = { count: bodies.length, methods: bodies.map((b) => b.payment_method),
      other: store.otherMethod, discount: store.discountAmount };
    // Euro-code: een wissel vraagt niets nieuws.
    const e = CheckoutPromo.createStore({ fetch: (url, opts) => { bodies.push(1); return Promise.resolve(new Response(JSON.stringify(euro))); } });
    e.context = { lines: [{ product_id: 1, quantity: 1 }] };
    e.input = 'EURO';
    await e.apply();
    const before = bodies.length;
    await e.setPaymentMethod('bitcoin');
    return { afterSwitch, euroExtra: bodies.length - before };
  }, [SATS_OTHER, SATS, EURO]);
  expect(r.afterSwitch).toEqual({ count: 3, methods: ['mollie', 'bitcoin', 'mollie'], other: true, discount: 0 });
  expect(r.euroExtra).toBe(0);
});

test('mixin: totaal en ladetotaal min de korting, cadeauteller telt geen korting', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'EURO';
    await store.apply();
    const checkout = CheckoutPromo.extendCheckout({
      $store: { promo: store }, items: [],
      get giftBusy() { return false; },
      get totalAmount() { return 20; },
    });
    const drawer = CheckoutPromo.extendDrawer({
      $store: { promo: store },
      get giftBusy() { return false; },
      get itemCount() { return 3; },
      get displayTotal() { return 20; },
    });
    return { total: checkout.totalAmount, drawer: drawer.displayTotal, count: drawer.itemCount };
  }, EURO);
  expect(r.total).toBeCloseTo(17.9, 5);
  expect(r.drawer).toBeCloseTo(17.9, 5);
  expect(r.count).toBe(3);
});

// Koude blik 17 nov (2): een sats-code onder de drempel ging met iDEAL wel mee in de order en
// de server weigerde dan de hele order. Een sats-code gaat alleen mee bij bitcoin.
test('sats onder de drempel: alleen bij bitcoin mee in de order', async ({ page }) => {
  await loadModule(page);
  const below = { ...SATS, status: 'onder_drempel', discount: '0.00', applies: false,
    threshold: '50.00', shortfall: '12.60', message: 'Nog € 12,60 tot je korting met NODERUNNERS.' };
  const r = await page.evaluate(async (quote) => {
    const out = {};
    for (const method of ['mollie', '', 'bitcoin']) {
      const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
      store.paymentMethod = method;
      store.context = { lines: [{ product_id: 1, quantity: 1 }] };
      store.input = 'NODERUNNERS';
      await store.apply();
      out[method || 'leeg'] = { below: store.below, payload: store.payloadFields() };
    }
    return out;
  }, below);
  expect(r.mollie).toEqual({ below: true, payload: {} });
  expect(r.leeg).toEqual({ below: true, payload: {} });
  expect(r.bitcoin).toEqual({ below: true, payload: { promo_code: 'NODERUNNERS' } });
});

test('quote-mand bevat opties en "er staat een tekst", zoals de order (koude blik 17 nov, 2e ronde)', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const c = CheckoutPromo.extendCheckout({ items: [
      { product_id: 7, quantity: 1, selected_option_ids: [3], custom_text: 'Hoera' },
      { product_id: 8, quantity: 2, custom_text: '   ' },
    ] });
    return c.promoContext();
  });
  expect(r).toEqual({ lines: [
    { product_id: 7, quantity: 1, selected_option_ids: [3], has_custom_text: true },
    { product_id: 8, quantity: 2, selected_option_ids: [], has_custom_text: false },
  ] });
});

test('btw-indicatie zakt mee met de korting, naar rato per tarief', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    // Basis-checkout zoals checkout.js: btw per regel uit de incl-prijs.
    const base = {
      items: [
        { price: '3.50', quantity: 1, vat_slug: 'laag' },
        { price: '4.50', quantity: 1, vat_slug: 'laag' },
      ],
      vatRates: { laag: 9, hoog: 21 },
      shippingCost: 0,
      shippingFeeVatRate: 21,
      get vatAmount() {
        let v = 0;
        this.items.forEach(i => { const t = parseFloat(i.price) * i.quantity; const r = this.vatRates[i.vat_slug];
          v += t * r / (100 + r); });
        return v;
      },
      get totalAmount() { return 8; },
    };
    const target = CheckoutPromo.extendCheckout(base);
    const out = { zonder: target.vatAmount };
    target.$store = { promo: { discountAmount: 2.10 } };
    out.euro = target.vatAmount;
    target.items = [{ price: '10.00', quantity: 1, vat_slug: 'laag' }, { price: '10.00', quantity: 1, vat_slug: 'hoog' }];
    target.$store.promo.discountAmount = 2.00;
    out.gemengd = target.vatAmount;
    target.$store.promo.discountAmount = 0;
    out.geen = target.vatAmount;
    return out;
  });
  // € 8,00 incl 9% -> € 0,66; na € 2,10 korting (€ 5,90) -> € 0,487 (order: € 0,48 / 0,49 na afronding per tarief).
  expect(r.zonder).toBeCloseTo(0.6606, 3);
  expect(r.euro).toBeCloseTo(5.90 * 9 / 109, 3);
  // € 10 laag + € 10 hoog, € 2 korting: elk € 1 minder.
  expect(r.gemengd).toBeCloseTo(9 * 9 / 109 + 9 * 21 / 121, 3);
  expect(r.geen).toBeCloseTo(10 * 9 / 109 + 10 * 21 / 121, 3);
});
