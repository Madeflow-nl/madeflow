// Actiecode in de checkout (static/js/webshop/checkout-promo-state.js).
// Borgt: de cadeauregel komt alleen uit de serverquote, onder de drempel geen regel
// maar de code gaat wel mee, onbekend valt weg, op gaat niet mee in de
// order, een late respons overschrijft niets, en er gaat nooit een e-mailadres mee.

const { test, expect } = require('@playwright/test');

const APPLIED = {
  status: 'toegepast', message: 'GRAANBROEDERS5 toegepast: Tarwebloem (5 kg) cadeau',
  code: 'GRAANBROEDERS5', product_id: 3368, product: 'Tarwebloem (5 kg)', image: '',
  normal_price: '13.25', threshold: '50.00', shortfall: '0.00',
};
const BELOW = { ...APPLIED, status: 'onder_drempel', shortfall: '11.60',
  message: 'Nog € 11,60 tot je gratis Tarwebloem (5 kg). Vanaf € 50 krijg je hem cadeau.' };
const UNKNOWN = { status: 'onbekend', message: 'Deze code kennen we niet of hij is verlopen.',
  code: '', product_id: null, product: '', image: '', normal_price: null, threshold: null, shortfall: null };
const SOLD_OUT = { ...UNKNOWN, status: 'op', message: 'Helaas, het cadeau is op. De actie is voorbij.' };

async function loadModule(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/checkout-promo-state.js' });
}

test('toepassen: genormaliseerd, regel en payload uit de serverquote', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const calls = [];
    const store = CheckoutPromo.createStore({
      fetch: (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return Promise.resolve(new Response(JSON.stringify(quote))); },
    });
    store.context = { lines: [{ product_id: 1, quantity: 2 }] };
    store.input = ' graanbroeders-5 ';
    await store.apply();
    return { calls, applied: store.applied, tone: store.tone, payload: store.payloadFields(), gratis: store.gratisLines() };
  }, APPLIED);
  expect(r.calls).toEqual([['/api/promo/quote/', { code: 'GRAANBROEDERS5', lines: [{ product_id: 1, quantity: 2 }] }]]);
  expect(r.applied).toBe(true);
  expect(r.tone).toBe('ok');
  expect(r.payload).toEqual({ promo_code: 'GRAANBROEDERS5' });
  expect(r.gratis).toEqual([{ product_id: 3368, quantity: 1 }]);
});

test('cadeau met meer stuks: de verzendquote telt het aantal uit de serverquote', async ({ page }) => {
  await loadModule(page);
  const gratis = await page.evaluate(async (quote) => {
    const store = CheckoutPromo.createStore({
      fetch: () => Promise.resolve(new Response(JSON.stringify(quote))),
    });
    store.context = { lines: [{ product_id: 1, quantity: 2 }] };
    store.input = 'GRAANBROEDERS5';
    await store.apply();
    return store.gratisLines();
  }, { ...APPLIED, quantity: 2, product: '2× Tarwebloem (5 kg)' });
  expect(gratis).toEqual([{ product_id: 3368, quantity: 2 }]);
});

test('onder de drempel: geen regel, wel de code in de order en voortgang', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'GRAANBROEDERS5';
    await store.apply();
    return { applied: store.applied, below: store.below, tone: store.tone, payload: store.payloadFields(),
      gratis: store.gratisLines(), progress: Math.round(store.progress) };
  }, BELOW);
  expect(r.applied).toBe(false);
  expect(r.below).toBe(true);
  expect(r.tone).toBe('bijna');
  expect(r.payload).toEqual({ promo_code: 'GRAANBROEDERS5' });
  expect(r.gratis).toEqual([]);
  expect(r.progress).toBe(77);
});

test('onbekend valt weg, op blijft staan maar gaat niet mee', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([unknown, soldOut]) => {
    const make = (quote) => {
      const store = CheckoutPromo.createStore({ fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
      store.context = { lines: [{ product_id: 1, quantity: 1 }] };
      store.input = 'CODE5';
      return store;
    };
    const a = make(unknown); await a.apply();
    const b = make(soldOut); await b.apply();
    return {
      a: { code: a.code, input: a.input, error: a.error, payload: a.payloadFields(), tone: a.tone },
      b: { code: b.code, error: b.error, payload: b.payloadFields() },
    };
  }, [UNKNOWN, SOLD_OUT]);
  expect(r.a).toEqual({ code: '', input: 'CODE5', error: UNKNOWN.message, payload: {}, tone: 'fout' });
  expect(r.b).toEqual({ code: 'CODE5', error: SOLD_OUT.message, payload: {} });
});

test('late respons van een oudere quote overschrijft de nieuwe niet', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([below, applied]) => {
    const resolvers = [];
    const store = CheckoutPromo.createStore({
      fetch: () => new Promise((resolve) => resolvers.push(resolve)),
    });
    store.context = { lines: [{ product_id: 1, quantity: 1 }] };
    store.input = 'GRAANBROEDERS5';
    const first = store.apply();
    store.context = { lines: [{ product_id: 1, quantity: 3 }] };
    const second = store.requote(true);
    await new Promise((r) => setTimeout(r, 0));  // beide fetches zijn nu gestart
    resolvers[1](new Response(JSON.stringify(applied)));
    await second;
    resolvers[0](new Response(JSON.stringify(below)));
    await first;
    return { status: store.quote.status, pending: store.pending };
  }, [BELOW, APPLIED]);
  expect(r).toEqual({ status: 'toegepast', pending: false });
});

test('leeg veld en netwerkfout: melding, niets in de order', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    const empty = CheckoutPromo.createStore({ fetch: () => Promise.reject(new Error('x')) });
    await empty.apply();
    const offline = CheckoutPromo.createStore({ fetch: () => Promise.reject(new Error('x')) });
    offline.context = { lines: [{ product_id: 1, quantity: 1 }] };
    offline.input = 'CODE5';
    await offline.apply();
    return { empty: empty.error, offline: offline.error, payload: offline.payloadFields(), code: offline.code };
  });
  expect(r.empty).toBe('Vul je actiecode in.');
  expect(r.offline).toContain('niet controleren');
  expect(r.payload).toEqual({});
  expect(r.code).toBe('CODE5');
});

test('zonder code geen verzoek bij mandwijziging; verwijderen wist alles', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (quote) => {
    let calls = 0;
    const store = CheckoutPromo.createStore({
      debounceMs: 0,
      fetch: () => { calls += 1; return Promise.resolve(new Response(JSON.stringify(quote))); },
    });
    store.setContext({ lines: [{ product_id: 1, quantity: 1 }] });
    await new Promise((r) => setTimeout(r, 10));
    const before = calls;
    store.input = 'GRAANBROEDERS5';
    await store.apply();
    store.remove();
    return { before, after: calls, active: store.active, input: store.input, payload: store.payloadFields() };
  }, APPLIED);
  expect(r.before).toBe(0);
  expect(r.after).toBe(1);
  expect(r.active).toBe(false);
  expect(r.input).toBe('');
  expect(r.payload).toEqual({});
});

test('focus na in- en uitklappen blijft in het eigen blok', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async () => {
    document.body.insertAdjacentHTML('beforeend',
      '<section id="blok"><div id="dicht"><input class="checkout-promo-input"></div>' +
      '<div class="checkout-promo-applied" style="display:none"><button class="checkout-promo-remove">Verwijderen</button></div></section>' +
      '<button id="elders">elders</button>');
    const store = CheckoutPromo.createStore({ fetch: () => Promise.reject(new Error('geen netwerk')) });
    const blok = document.getElementById('blok');
    const wacht = () => new Promise((res) => setTimeout(res, 120));
    blok.querySelector('input').focus();
    store.focusAfterToggle(blok, true);
    // Zoals x-show: eerst het veld weg, iets later het ingeklapte blok zichtbaar.
    document.getElementById('dicht').style.display = 'none';
    setTimeout(() => { blok.querySelector('.checkout-promo-applied').style.display = ''; }, 40);
    await wacht();
    const naToepassen = document.activeElement.className;
    document.getElementById('elders').focus();
    document.getElementById('dicht').style.display = '';
    store.focusAfterToggle(blok, false);
    await wacht();
    return { naToepassen, focusElders: document.activeElement.id };
  });
  expect(r.naToepassen).toBe('checkout-promo-remove');
  expect(r.focusElders).toBe('elders');
});
