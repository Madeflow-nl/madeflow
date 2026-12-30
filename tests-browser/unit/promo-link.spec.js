// Deeplink ?code=X (static/js/webshop/promo-link.js, docs/features/actiecodes.md).
// Borgt: alleen "toegepast" legt het cadeau in het mandje; eruit houdt de code maar
// stuurt hem niet mee (besluit 3a); voorbij/op tonen een melding en sluiten wist de code;
// de quote vraagt alleen de code met een lege mand; ?code= gaat uit de adresbalk.

const { test, expect } = require('@playwright/test');

const APPLIED = { status: 'toegepast', message: 'X', code: 'BROODJECADEAU', product_id: 7,
  product: 'Desembrood', image: '', normal_price: '4.50', threshold: '0.00', shortfall: '0.00',
  allows_post: false };

async function loadModule(page) {
  await page.goto('/');
  await page.addScriptTag({ url: '/static/js/webshop/promo-link.js' });
}

function memoryStorage() {
  return `(function(){ var d = {}; return { getItem: function(k){ return k in d ? d[k] : null; },
    setItem: function(k, v){ d[k] = String(v); }, removeItem: function(k){ delete d[k]; } }; })()`;
}

test('geldig: cadeau in het mandje, code in de payload, quote met lege mand', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([quote, mem]) => {
    const calls = [];
    const storage = eval(mem);
    const store = PromoLink.createStore({ storage,
      fetch: (url, opts) => { calls.push([url, JSON.parse(opts.body)]); return Promise.resolve(new Response(JSON.stringify(quote))); } });
    await store.start('BROODJECADEAU');
    return { calls, state: store.state, inCart: store.inCart, payload: store.payloadFields(),
      post: store.allowsPost, saved: JSON.parse(storage.getItem('promo_link')) };
  }, [APPLIED, memoryStorage()]);
  expect(r.calls).toEqual([['/api/promo/quote/', { code: 'BROODJECADEAU', lines: [] }]]);
  expect(r.state).toBe('geldig');
  expect(r.inCart).toBe(true);
  expect(r.payload).toEqual({ promo_code: 'BROODJECADEAU' });
  expect(r.post).toBe(false);
  expect(r.saved).toEqual({ code: 'BROODJECADEAU', removed: false, dismissed: false });
});

test('eruit: code blijft, gaat niet mee; terugzetten en een verse link herstellen', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([quote, mem]) => {
    const storage = eval(mem);
    const fetch = () => Promise.resolve(new Response(JSON.stringify(quote)));
    const store = PromoLink.createStore({ storage, fetch });
    await store.start('BROODJECADEAU');
    store.remove();
    const out = { state: store.state, inCart: store.inCart, payload: store.payloadFields() };
    const next = PromoLink.createStore({ storage, fetch });
    await next.start('');  // volgende pagina in dit tabblad
    out.nextState = next.state;
    next.restore();
    out.restored = next.payloadFields();
    next.remove();
    const fresh = PromoLink.createStore({ storage, fetch });
    await fresh.start('BROODJECADEAU');  // link nog eens geopend
    out.freshState = fresh.state;
    return out;
  }, [APPLIED, memoryStorage()]);
  expect(r.state).toBe('eruit');
  expect(r.inCart).toBe(false);
  expect(r.payload).toEqual({});
  expect(r.nextState).toBe('eruit');
  expect(r.restored).toEqual({ promo_code: 'BROODJECADEAU' });
  expect(r.freshState).toBe('geldig');
});

test('voorbij, op en drempel: geen cadeau; sluiten wist de code', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async ([quote, mem]) => {
    const out = {};
    for (const status of ['onbekend', 'op', 'onder_drempel']) {
      const storage = eval(mem);
      const store = PromoLink.createStore({ storage,
        fetch: () => Promise.resolve(new Response(JSON.stringify({ ...quote, status }))) });
      await store.start('OUD');
      out[status] = { state: store.state, inCart: store.inCart, payload: store.payloadFields() };
      store.dismiss();
      out[status].after = [store.state, storage.getItem('promo_link')];
    }
    return out;
  }, [APPLIED, memoryStorage()]);
  expect(r.onbekend).toEqual({ state: 'voorbij', inCart: false, payload: {}, after: ['', null] });
  expect(r.op.state).toBe('op');
  expect(r.onder_drempel.state).toBe('drempel');
  expect(r.onder_drempel.inCart).toBe(false);
});

test('offline of ratelimit: niets tonen, code blijft bewaard', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (mem) => {
    const storage = eval(mem);
    const store = PromoLink.createStore({ storage, fetch: () => Promise.reject(new Error('net')) });
    await store.start('BROODJECADEAU');
    const limited = PromoLink.createStore({ storage, fetch: () => Promise.resolve(new Response('{}', { status: 403 })) });
    await limited.start('');
    return { state: store.state, inCart: store.inCart, limited: limited.state, saved: storage.getItem('promo_link') !== null };
  }, memoryStorage());
  expect(r).toEqual({ state: '', inCart: false, limited: '', saved: true });
});

test('?code= gaat uit de adresbalk, de rest blijft', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(() => {
    const replaced = [];
    const hist = { state: null, replaceState: (s, t, url) => replaced.push(url) };
    PromoLink.stripCode({ pathname: '/assortiment/', search: '?browse=1&code=X1Y', hash: '' }, hist);
    PromoLink.stripCode({ pathname: '/assortiment/', search: '?browse=1', hash: '' }, hist);
    const el = document.createElement('script');
    el.type = 'application/json'; el.id = 'promo-link-code'; el.textContent = '"BROODJECADEAU"';
    document.body.appendChild(el);
    return { replaced, code: PromoLink.codeFromPage(document) };
  });
  expect(r.replaced).toEqual(['/assortiment/?browse=1']);
  expect(r.code).toBe('BROODJECADEAU');
});

test('kortingscode via de link: geen cadeau, geen mandregel, banner "ingevuld" (koude blik 17 nov, 2e ronde)', async ({ page }) => {
  await loadModule(page);
  const r = await page.evaluate(async (mem) => {
    const quotes = {
      sats: { status: 'andere_betaalmethode', message: 'Geldt bij betalen met bitcoin.', code: 'NODERUNNERS',
        product_id: null, product: '', kind: 'sats', discount: '0.00', applies: false },
      euro: { status: 'toegepast', message: 'X toegepast: € 0 korting', code: 'TWEETIEN', product_id: null,
        product: '', kind: 'eur', discount: '0.00', applies: true },
      drempel: { status: 'onder_drempel', message: 'Nog € 20 tot je korting met VIJF.', code: 'VIJF',
        product_id: null, product: '', kind: 'pct', discount: '0.00', applies: false },
      op: { status: 'op', message: 'Deze actie is op.', code: 'TWEETIEN', kind: 'eur' },
    };
    const out = {};
    for (const [name, quote] of Object.entries(quotes)) {
      const store = PromoLink.createStore({ storage: eval(mem),
        fetch: () => Promise.resolve(new Response(JSON.stringify(quote))) });
      await store.start(quote.code);
      out[name] = { state: store.state, inCart: store.inCart, wantsCart: store.wantsCart,
        pending: store.pendingDiscount, note: store.discountNote, payload: store.payloadFields() };
    }
    return out;
  }, memoryStorage());
  expect(r.sats).toEqual({ state: 'klaar', inCart: false, wantsCart: false, pending: true,
    note: 'Geldt bij betalen met bitcoin.', payload: {} });
  expect(r.euro).toEqual({ state: 'klaar', inCart: false, wantsCart: false, pending: true, note: '', payload: {} });
  expect(r.drempel.state).toBe('klaar');
  expect(r.drempel.note).toBe('Nog € 20 tot je korting met VIJF.');
  expect(r.op.state).toBe('op');
  expect(r.op.pending).toBe(false);
});
