// Voordeur: de eerste "In mandje" zonder dag vraagt eerst de dag (docs/features/uitverkocht-duidelijk.md, C).
// Laadt voordeur.js (+ mandje-gekort.js en Alpine voor de melding) met een nep-productpagina.
//
// Draaien: npx playwright test --config=playwright.unit.config.js tests-browser/unit/voordeur.spec.js

const { test, expect } = require('@playwright/test');

async function boot(page, opties) {
  const o = Object.assign({ vlag: true, query: '', taal: 'nl', catalogus: null }, opties || {});
  await page.goto('/' + o.query);
  await page.evaluate(([taal, catalogus]) => {
    // Paginataal (de testserver zelf zet lang="en") en nep-catalogus zoals language_catalog_url hem vóór de scripts zet (26T009).
    if (taal) document.documentElement.setAttribute('lang', taal);
    if (catalogus) window.django = { gettext: (s) => (catalogus[s] || s) };
  }, [o.taal, o.catalogus]);
  await page.evaluate((vlag) => {
    document.body.innerHTML = '<script type="application/json" id="voordeur-aan">' + JSON.stringify(vlag) + '</script>';
    window.__events = [];
    window.addEventListener('open-date-picker', (e) => window.__events.push(e.detail));
    window.__comp = {
      products: [], detailVariant: 'oud', detailOptions: ['oud'], toegevoegd: [], toasts: [],
      addToCart(product, qty, tekst, fee) {
        this.toegevoegd.push({ id: product.id, qty: qty, variant: this.detailVariant && this.detailVariant.id, opties: this.detailOptions });
      },
      showToast(m) { this.toasts.push(m); },
      geopend: [],
      openDetailPanel(p) { this.geopend.push(p.id); },
      _kiesVariant(p, v) { this.gekozenVariant = v; },
    };
  }, o.vlag);
  await page.addScriptTag({ url: '/static/js/webshop/cart-availability.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-gekort.js' });
  await page.addScriptTag({ url: '/static/js/webshop/voordeur.js' });
  await page.addScriptTag({ url: '/static/vendor/alpinejs-3.14.8.min.js' });
  await page.evaluate(() => { try { if (window.Alpine) Alpine.start(); } catch (e) { /* al gestart */ } });
  await page.waitForFunction(() => window.Alpine && Alpine.store('mandjeGekort'));
}

const PAIN = { id: 7, name: 'Pain aux Ceréalés', availability: { available: 5, sold_out: false } };

function wacht(page, product, variant, qty) {
  return page.evaluate(([p, v, q]) => {
    window.__comp.detailOptions = [{ id: 3 }];
    return window.Voordeur.wachtOpDag(window.__comp, p, v, q, null, 0);
  }, [product, variant || null, qty || 1]);
}

function kiesDag(page, dag, verse) {
  return page.evaluate(([d, producten]) => {
    window.dispatchEvent(new CustomEvent('date-changed', { detail: { date: d } }));
    window.dispatchEvent(new CustomEvent('voordeur-dicht'));
    window.__comp.products = producten;
    return new Promise((ok) => setTimeout(() => { window.Voordeur.naHerladen(window.__comp, d); ok(); }, 10));
  }, [dag, verse]);
}

function comp(page) {
  return page.evaluate(() => ({
    toegevoegd: window.__comp.toegevoegd, toasts: window.__comp.toasts, events: window.__events,
    variant: window.__comp.detailVariant, melding: Alpine.store('mandjeGekort').zinnen.slice(),
  }));
}

test('zonder dag: paneel open met de vraag, na kiezen gaat het product erin', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await boot(page);
  expect(await wacht(page, PAIN, null, 2)).toBe(true);
  let c = await comp(page);
  expect(c.events).toEqual([{ voordeur: true }]);
  expect(c.toegevoegd).toEqual([]);
  await kiesDag(page, '2026-10-09', [Object.assign({}, PAIN, { availability: { available: 1, sold_out: false } })]);
  c = await comp(page);
  expect(c.toegevoegd).toEqual([{ id: 7, qty: 1, variant: null, opties: [{ id: 3 }] }]);
  expect(c.toasts).toEqual(['Pain aux Ceréalés toegevoegd voor vrijdag 9 oktober']);
  expect(c.variant).toBe('oud');
});

test('variant uit het paneel gaat mee', async ({ page }) => {
  await boot(page);
  const variant = { id: 71, variant_name: '1 kg', availability: { available: 3, sold_out: false } };
  await wacht(page, Object.assign({}, PAIN, { variants: [variant] }), variant, 1);
  await kiesDag(page, '2026-10-09', [Object.assign({}, PAIN, { variants: [variant] })]);
  expect((await comp(page)).toegevoegd).toEqual([{ id: 7, qty: 1, variant: 71, opties: [{ id: 3 }] }]);
});

test('op op de gekozen dag: niets erin, melding boven het mandje', async ({ page }) => {
  await boot(page);
  await wacht(page, PAIN, null, 1);
  await kiesDag(page, '2026-10-09', [Object.assign({}, PAIN, { availability: { available: 0, sold_out: true } })]);
  const c = await comp(page);
  expect(c.toegevoegd).toEqual([]);
  expect(c.melding).toEqual(['Op vrijdag 9 oktober is Pain aux Ceréalés op.']);
});

test('paneel dicht zonder kiezen: niets in het mandje, ook niet bij een latere dag', async ({ page }) => {
  await boot(page);
  await wacht(page, PAIN, null, 1);
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('voordeur-dicht')));
  await page.waitForTimeout(20);
  await kiesDag(page, '2026-10-09', [PAIN]);
  expect((await comp(page)).toegevoegd).toEqual([]);
});

test('met een gekozen dag, een boeking of de vlag uit: gewoon door', async ({ page }) => {
  await boot(page, { query: '?date=2026-10-09' });
  expect(await wacht(page, PAIN)).toBe(false);
  await boot(page);
  expect(await wacht(page, Object.assign({}, PAIN, { is_boeking: true }))).toBe(false);
  await boot(page, { vlag: false });
  expect(await wacht(page, PAIN)).toBe(false);
  expect((await comp(page)).events).toEqual([]);
});


test('andere paginataal: hele zinnen uit de catalogus met de dagnaam in die taal (26T009)', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const catalogus = {
    'Op %(dag)s is %(naam)s op.': 'Plus de %(naam)s disponible le %(dag)s.',
    '%(naam)s toegevoegd voor %(dag)s': 'Dans votre panier pour le %(dag)s\u00a0: %(naam)s',
  };
  await boot(page, { taal: 'fr', catalogus });
  await wacht(page, PAIN, null, 1);
  await kiesDag(page, '2026-10-09', [PAIN]);
  expect((await comp(page)).toasts).toEqual(['Dans votre panier pour le vendredi 9 octobre\u00a0: Pain aux Ceréalés']);
  await boot(page, { taal: 'fr', catalogus });
  await wacht(page, PAIN, null, 1);
  await kiesDag(page, '2026-10-09', [Object.assign({}, PAIN, { availability: { available: 0, sold_out: true } })]);
  expect((await comp(page)).melding).toEqual(['Plus de Pain aux Ceréalés disponible le vendredi 9 octobre.']);
});


// Kerststol uit de nieuwsbrief (15 nov 2026): link naar een product dat pas later kan.
const STOL = { id: 1866, name: 'Kerststol groot', available_from: '2999-12-01', availability: { available: 9, sold_out: false } };

test('link naar een product dat nog niet kan: eerst de dag, daarna het paneel van die dag', async ({ page }) => {
  await boot(page);
  expect(await page.evaluate((p) => window.Voordeur.linkVraagtDag(p, 5), STOL)).toBe(true);
  expect(await page.evaluate(() => window.Voordeur.wachtendId())).toBe(1866);
  expect(await page.evaluate(() => window.CartAvailability.cartProductIds())).toEqual([1866]);
  await kiesDag(page, '2999-12-03', [STOL]);
  const c = await page.evaluate(() => ({ geopend: window.__comp.geopend, v: window.__comp.gekozenVariant, t: window.__comp.toegevoegd }));
  expect(c).toEqual({ geopend: [1866], v: 5, t: [] });
  expect(await page.evaluate(() => window.Voordeur.wachtendId())).toBe(null);
});

test('link naar een product dat al kan: gewoon het paneel (geen dagvraag)', async ({ page }) => {
  await boot(page);
  const nu = Object.assign({}, STOL, { available_from: null });
  expect(await page.evaluate((p) => window.Voordeur.linkVraagtDag(p, NaN), nu)).toBe(false);
  expect((await comp(page)).events).toEqual([]);
});

test('product er niet op de gekozen dag: melding in plaats van stil niets', async ({ page }) => {
  await boot(page);
  await wacht(page, STOL, null, 1);
  await kiesDag(page, '2026-11-20', []);
  const c = await comp(page);
  expect(c.toegevoegd).toEqual([]);
  expect(c.melding).toEqual(['Kerststol groot is er niet op vrijdag 20 november. Kies een andere dag.']);
});

test('paneel dicht zonder kiezen: wachtend product los, kalender krijgt voordeur-los', async ({ page }) => {
  await boot(page);
  await page.evaluate(() => { window.__los = 0; window.addEventListener('voordeur-los', () => { window.__los++; }); });
  await page.evaluate((p) => window.Voordeur.linkVraagtDag(p), STOL);
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('voordeur-dicht')));
  await page.waitForTimeout(20);
  expect(await page.evaluate(() => [window.Voordeur.wachtendId(), window.__los])).toEqual([null, 1]);
});
