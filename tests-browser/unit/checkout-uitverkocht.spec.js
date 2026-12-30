// Kaart bij de dag als het mandje niet past (docs/features/uitverkocht-duidelijk.md, A).
// Boot de echte `checkout`-component met gemockte /api-calls; /api/available-dates/
// antwoordt met `capacity_problems` + `voorstel_dag` zoals de server.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/checkout-uitverkocht.spec.js

const { test, expect } = require('@playwright/test');
const { loadCheckoutScripts } = require('../helpers/checkout-scripts');

const CONFIG = {
  available_dates: [{ date: '2026-10-09' }, { date: '2026-10-10' }], closed_dates: [],
  allowed_payment_methods: ['mollie'], payment_method_labels: { mollie: 'Online betalen' },
  vat_rates: { laag: '9.00' },
};
const CART = [
  { product_id: 7, cart_key: '7', name: 'Pain aux Ceréalés', price: '5.00', quantity: 2, vat_slug: 'laag' },
  { product_id: 8, cart_key: '8', name: 'Zondagsbrood', price: '4.00', quantity: 1, vat_slug: 'laag' },
];

function probleem(soort, producten, extra) {
  return Object.assign({ soort: soort, producten: producten, dag: '2026-10-09', nog: 0, gevraagd: 2 }, extra || {});
}

async function boot(page, antwoord, requests, opties) {
  const o = opties || {};
  await page.route('**/api/pickup-locations/**', (r) => r.fulfill({ json: [] }));
  await page.route('**/api/checkout-config/**', (r) => r.fulfill({ json: CONFIG }));
  await page.route('**/api/available-dates/**', async (r) => {
    const url = new URL(r.request().url());
    if (requests) requests.push(url.searchParams);
    const res = await antwoord(url.searchParams);
    if (res && res.delay) await new Promise((ok) => setTimeout(ok, res.delay));
    return r.fulfill({ json: res && res.json ? res.json : res });
  });
  await page.goto('/');
  await page.evaluate((a) => {
    // Paginataal zoals base.html hem zet (49T028); de nep-catalogus vóór de scripts.
    document.documentElement.setAttribute('lang', a.taal || 'nl');
    if (a.catalogus) {
      window.django = { gettext: (s) => a.catalogus[s] || s, pgettext: (c, s) => a.catalogus[s] || s };
    }
    localStorage.clear(); localStorage.setItem('cart', JSON.stringify(a.cart));
  }, { cart: CART, taal: o.taal, catalogus: o.catalogus });
  await page.evaluate(() => {
    document.body.innerHTML = '<div id="app" x-data="checkout(\'pickup_and_delivery\', {}, false)"></div>';
  });
  for (const src of ['calendar-utils.js', 'cart-availability.js'].concat(o.extra || []).concat(['checkout-uitverkocht.js',
    'checkout-payment-label.js', 'checkout-drawer.js'])) {
    await page.addScriptTag({ url: '/static/js/webshop/' + src });
  }
  await loadCheckoutScripts(page);
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.$data(document.querySelector('#app'))
    && Alpine.$data(document.querySelector('#app'))._idempotencyKey);
}

function kies(page, dag) {
  return page.evaluate((d) => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.selectedDate = d;
    return c.controleerDag();
  }, dag);
}

function staat(page) {
  return page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#app'));
    return {
      dagPastNiet: c.dagPastNiet, zinnen: c.uitverkochtZinnen, voorstel: c.voorstelTekst,
      verlaag: c.verlaagKnoppen.map((k) => k.label), eruit: c.eruitTekst, dag: c.selectedDate,
      mandje: c.items.map((i) => i.product_id + ':' + i.quantity),
    };
  });
}

const PAIN = { id: 7, naam: 'Pain aux Ceréalés' };
const ZONDAG = { id: 8, naam: 'Zondagsbrood' };

test('product op: zin, voorstel en haal-eruit; aantallen gaan mee', async ({ page }) => {
  const requests = [];
  await boot(page, () => ({ capacity_problems: [probleem('op', [PAIN])], voorstel_dag: '2026-10-10' }), requests);
  await kies(page, '2026-10-09');
  const s = await staat(page);
  expect(s.dagPastNiet).toBe(true);
  expect(s.zinnen).toEqual(['Pain aux Ceréalés is op vrijdag 9 oktober uitverkocht.']);
  expect(s.voorstel).toBe('Bestel alles voor zaterdag 10 oktober');
  expect(s.eruit).toBe('Haal Pain aux Ceréalés uit je mandje');
  const laatste = requests[requests.length - 1];
  expect(laatste.get('aantallen')).toBe('7:2,8:1');
  expect(laatste.get('date')).toBe('2026-10-09');
});

test('deels: zin en "Maak er 1 van" verlaagt het aantal', async ({ page }) => {
  await boot(page, (q) => (q.get('aantallen') === '7:2,8:1'
    ? { capacity_problems: [probleem('deels', [PAIN], { nog: 1 })], voorstel_dag: '2026-10-10' }
    : { capacity_problems: [], voorstel_dag: '2026-10-09' }));
  await kies(page, '2026-10-09');
  let s = await staat(page);
  expect(s.zinnen).toEqual(['Op vrijdag 9 oktober is er nog 1 Pain aux Ceréalés.']);
  expect(s.verlaag).toEqual(['Maak er 1 van']);
  await page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.maakErVan(c.verlaagKnoppen[0]);
  });
  await page.waitForFunction(() => !Alpine.$data(document.querySelector('#app')).dagPastNiet);
  s = await staat(page);
  expect(s.mandje).toEqual(['7:1', '8:1']);
});

test('samen (pot): beide namen, uitverkocht bij deze aantallen, geen haal-eruit', async ({ page }) => {
  await boot(page, () => ({ capacity_problems: [probleem('samen', [PAIN, ZONDAG])], voorstel_dag: '2026-10-10' }));
  await kies(page, '2026-10-09');
  const s = await staat(page);
  expect(s.zinnen).toEqual([
    'Pain aux Ceréalés en Zondagsbrood zijn op vrijdag 9 oktober uitverkocht bij deze aantallen, minder kan wel.',
  ]);
  expect(s.eruit).toBe('');
  expect(s.zinnen.join(' ')).not.toMatch(/deeg|kg|kilo/);
});

test('geen voorstel binnen 14 dagen: geen hoofdknop', async ({ page }) => {
  await boot(page, () => ({ capacity_problems: [probleem('op', [PAIN])], voorstel_dag: null }));
  await kies(page, '2026-10-09');
  const s = await staat(page);
  expect(s.dagPastNiet).toBe(true);
  expect(s.voorstel).toBe('');
});

test('voorstel kiezen zet de dag en de kaart verdwijnt', async ({ page }) => {
  await boot(page, (q) => (q.get('date') === '2026-10-09'
    ? { capacity_problems: [probleem('op', [PAIN])], voorstel_dag: '2026-10-10' }
    : { capacity_problems: [], voorstel_dag: '2026-10-10' }));
  await kies(page, '2026-10-09');
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).kiesVoorstel());
  await page.waitForFunction(() => !Alpine.$data(document.querySelector('#app')).dagPastNiet);
  expect((await staat(page)).dag).toBe('2026-10-10');
});

test('oude respons zonder capacity_problems: geen kaart; weigering zonder: foutregel blijft', async ({ page }) => {
  await boot(page, () => ({ available_dates: [] }));
  await kies(page, '2026-10-09');
  expect((await staat(page)).dagPastNiet).toBe(false);
  const opgevangen = await page.evaluate(() => Alpine.$data(document.querySelector('#app'))
    .toonWeigering({ error: 'Er ging iets mis.' }));
  expect(opgevangen).toBe(false);
});

test('weigering bij indienen vult dezelfde kaart, het voorstel komt erbij', async ({ page }) => {
  let vol = false;  // de dag liep vol tussen kiezen en indienen
  await boot(page, () => (vol
    ? { capacity_problems: [probleem('op', [PAIN])], voorstel_dag: '2026-10-10' }
    : { capacity_problems: [], voorstel_dag: '2026-10-09' }));
  await kies(page, '2026-10-09');
  expect((await staat(page)).dagPastNiet).toBe(false);
  vol = true;
  const opgevangen = await page.evaluate(() => Alpine.$data(document.querySelector('#app'))
    .toonWeigering({ error: 'x', capacity_problems: [{ soort: 'op', producten: [{ id: 7, naam: 'Pain aux Ceréalés' }], dag: '2026-10-09', nog: 0, gevraagd: 2 }] }));
  expect(opgevangen).toBe(true);
  const s = await staat(page);
  expect(s.zinnen).toEqual(['Pain aux Ceréalés is op vrijdag 9 oktober uitverkocht.']);
  await page.waitForFunction(() => Alpine.$data(document.querySelector('#app')).voorstelTekst !== '');
  expect((await staat(page)).voorstel).toBe('Bestel alles voor zaterdag 10 oktober');
});

test('een ouder antwoord overschrijft een nieuwer niet', async ({ page }) => {
  await boot(page, (q) => (q.get('date') === '2026-10-09'
    ? { delay: 400, json: { capacity_problems: [probleem('op', [PAIN])], voorstel_dag: null } }
    : { capacity_problems: [], voorstel_dag: '2026-10-10' }));
  await page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.selectedDate = '2026-10-09';
    c.controleerDag();
    c.selectedDate = '2026-10-10';
    return c.controleerDag();
  });
  await page.waitForTimeout(600);
  expect((await staat(page)).dagPastNiet).toBe(false);
});

const WEIGERING = { error: 'x', capacity_problems: [probleem('op', [PAIN])] };

function dienWeigeringIn(page) {
  return page.evaluate((w) => Alpine.$data(document.querySelector('#app')).toonWeigering(w), WEIGERING);
}

test('weigering blijft staan als de voorspelling "past" zegt of niet antwoordt', async ({ page }) => {
  let faal = false;
  await boot(page, () => (faal ? { json: null } : { capacity_problems: [], voorstel_dag: '2026-10-09' }));
  await page.route('**/api/available-dates/**', (r) => (faal
    ? r.fulfill({ status: 429, body: 'Too Many Requests' })
    : r.fulfill({ json: { capacity_problems: [], voorstel_dag: '2026-10-09' } })));
  await kies(page, '2026-10-09');
  expect(await dienWeigeringIn(page)).toBe(true);
  await page.waitForTimeout(300);
  let s = await staat(page);
  expect(s.dagPastNiet).toBe(true);
  expect(s.zinnen).toEqual(['Pain aux Ceréalés is op vrijdag 9 oktober uitverkocht.']);
  expect(s.voorstel).toBe('');
  faal = true;
  await page.evaluate(() => Alpine.$data(document.querySelector('#app')).controleerDag());
  expect((await staat(page)).dagPastNiet).toBe(true);
  // Ander mandje: de weigering gold voor het oude, de voorspelling beslist weer.
  faal = false;
  await page.evaluate(() => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.items = c.items.filter((i) => i.product_id !== 8);
    return c.controleerDag();
  });
  s = await staat(page);
  expect(s.dagPastNiet).toBe(false);
});

test('boeking of post zonder dag: geen kaart, de foutregel blijft', async ({ page }) => {
  await boot(page, () => ({ capacity_problems: [probleem('op', [PAIN])], voorstel_dag: '2026-10-10' }),
    null, { extra: ['checkout-verzenden.js'] });
  await kies(page, '2026-10-09');
  expect((await staat(page)).dagPastNiet).toBe(true);
  const post = await page.evaluate(async (w) => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.dagKiezen = false;
    c.fulfilmentType = 'delivery';
    await new Promise((ok) => setTimeout(ok, 100));
    return { verzendtZonderDag: c.verzendtZonderDag, dagPastNiet: c.dagPastNiet, opgevangen: c.toonWeigering(w) };
  }, WEIGERING);
  expect(post).toEqual({ verzendtZonderDag: true, dagPastNiet: false, opgevangen: false });
  const boeking = await page.evaluate((w) => {
    const c = Alpine.$data(document.querySelector('#app'));
    c.fulfilmentType = 'pickup';
    c.isBoeking = true;
    return { dagPastNiet: c.dagPastNiet, opgevangen: c.toonWeigering(w) };
  }, WEIGERING);
  expect(boeking).toEqual({ dagPastNiet: false, opgevangen: false });
});

test('snel klikken in het mandje: een vraag als het klikken stopt', async ({ page }) => {
  const requests = [];
  await boot(page, () => ({ capacity_problems: [], voorstel_dag: '2026-10-09' }), requests);
  await kies(page, '2026-10-09');
  const voor = requests.length;
  await page.evaluate(async () => {
    const c = Alpine.$data(document.querySelector('#app'));
    for (let i = 0; i < 4; i++) {
      c.items = c.items.map((it) => Object.assign({}, it, { quantity: it.quantity + 1 }));
      await new Promise((ok) => setTimeout(ok, 50));
    }
  });
  await page.waitForTimeout(700);
  expect(requests.length - voor).toBe(1);
  expect(requests[requests.length - 1].get('aantallen')).toBe('7:6,8:5');
});

test('paginataal FR: zinnen en knoppen uit de catalogus, dag via Intl', async ({ page }) => {
  const catalogus = {
    '%(naam)s is op %(dag)s uitverkocht.': '%(naam)s est épuisé le %(dag)s.',
    'Bestel alles voor %(dag)s': 'Tout commander pour le %(dag)s',
    'Haal %(naam)s uit je mandje': 'Retirer %(naam)s du panier',
    'Op %(dag)s is er nog %(aantal)s %(naam)s.': 'Pour %(naam)s, il n’en reste que %(aantal)s le %(dag)s.',
    'Maak er %(aantal)s van': 'Passer à %(aantal)s',
  };
  await boot(page, () => ({
    capacity_problems: [probleem('op', [PAIN]), probleem('deels', [ZONDAG], { nog: 1 })], voorstel_dag: '2026-10-10',
  }), null, { taal: 'fr', catalogus: catalogus });
  await kies(page, '2026-10-09');
  const s = await staat(page);
  expect(s.zinnen).toEqual([
    'Pain aux Ceréalés est épuisé le vendredi 9 octobre.',
    'Pour Zondagsbrood, il n’en reste que 1 le vendredi 9 octobre.',
  ]);
  expect(s.voorstel).toBe('Tout commander pour le samedi 10 octobre');
  expect(s.eruit).toBe('Retirer Pain aux Ceréalés du panier');
  expect(s.verlaag).toEqual(['Passer à 1']);
});
