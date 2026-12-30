// Browser-unit-test voor de maling x gewicht-keuze (static/js/webshop/variant-assen.js
// en de kies-logica in products-page.js). Ontwerp A, akkoord 28 sep 2026.

const { test, expect } = require('@playwright/test');

const KOFFIE = [
  { id: 1, variant_name: 'Bonen 250 g', price: '10.50', availability: { available: 6, sold_out: false, low_stock: false } },
  { id: 2, variant_name: 'Bonen 1 kg', price: '42.50', availability: { available: 0, sold_out: true } },
  { id: 3, variant_name: 'Gemalen filter 250 g', price: '10.50', availability: { available: 2, sold_out: false, low_stock: true } },
  { id: 4, variant_name: 'Gemalen filter 1 kg', price: '42.50', on_order: true, levertijd_dagen: 7 },
];

async function laad(page) {
  await page.goto('/');
  await page.evaluate(() => {
    window.__factories = {};
    window.Alpine = { data: (name, fn) => { window.__factories[name] = fn; } };
  });
  await page.addScriptTag({ url: '/static/js/webshop/variant-assen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/mandje-toevoegen.js' });
  await page.addScriptTag({ url: '/static/js/webshop/products-page.js' });
  await page.evaluate(() => document.dispatchEvent(new Event('alpine:init')));
}

test('namen worden maling en gewicht, "gemalen" valt weg', async ({ page }) => {
  await laad(page);
  const assen = await page.evaluate((v) => {
    const a = window.VariantAssen.splits(v);
    return [a.malingen, a.gewichten, a.vind('Filter', '1 kg').id];
  }, KOFFIE);
  expect(assen).toEqual([['Bonen', 'Filter'], ['250 g', '1 kg'], 4]);
});

test('niet op te splitsen namen houden de gewone knoppen', async ({ page }) => {
  await laad(page);
  const uit = await page.evaluate(() => [
    window.VariantAssen.splits([{ variant_name: 'Heel' }, { variant_name: 'Punt' }]),
    window.VariantAssen.splits([{ variant_name: 'Bonen 250 g' }]),
  ]);
  expect(uit).toEqual([null, null]);
});

test('bij openen staat de eerste beschikbare zak gekozen', async ({ page }) => {
  await laad(page);
  const keuze = await page.evaluate((v) => {
    const c = window.__factories.webshop();
    c.openDetailPanel({ id: 9, name: 'Colombia', image: '', variants: v });
    return [c.detailMaling, c.detailGewicht, c.detailVariant.id];
  }, KOFFIE);
  expect(keuze).toEqual(['Bonen', '250 g', 1]);
});

test('een lege zak is niet te kiezen; maling wisselen pakt een gewicht dat er is', async ({ page }) => {
  await laad(page);
  const r = await page.evaluate((v) => {
    const c = window.__factories.webshop();
    c.openDetailPanel({ id: 9, name: 'Colombia', image: '', variants: v });
    c.kiesGewicht('1 kg');                 // Bonen 1 kg is op: blijft 250 g
    const naLeeg = c.detailVariant.id;
    c.kiesMaling('Filter');
    c.kiesGewicht('1 kg');
    return [naLeeg, c.detailVariant.id, c.variantStatusTekst(c.detailVariant)];
  }, KOFFIE);
  expect(r).toEqual([1, 4, 'Op bestelling, 7 dagen']);
});

test('statusregel: op voorraad, bijna op, uitverkocht', async ({ page }) => {
  await laad(page);
  const t = await page.evaluate((v) => {
    const c = window.__factories.webshop();
    return [c.variantStatusTekst(v[0]), c.variantStatusTekst(v[2]), c.variantStatusTekst(v[1])];
  }, KOFFIE);
  expect(t).toEqual(['Op voorraad', 'Nog 2', 'Uitverkocht']);
});

test('kaartprijs: "Vanaf" + laagste bij verschillende prijzen, anders de prijs zelf', async ({ page }) => {
  await laad(page);
  const t = await page.evaluate((v) => {
    const c = window.__factories.webshop();
    const gelijk = v.map((x) => Object.assign({}, x, { price: '10.50' }));
    return [
      c.kaartPrijs({ price: '10.50', variants: v }),
      c.kaartPrijs({ price: '10.50', variants: gelijk }),
      c.kaartPrijs({ price: '4.25', variants: [] }),
      c.kaartPrijs({ price: null, variants: v }),
    ];
  }, KOFFIE);
  expect(t.map((s) => s.replace(/\s/g, ' '))).toEqual(['Vanaf € 10,50', '€ 10,50', '€ 4,25', 'Prijs op aanvraag']);
});

// Prod 12 okt 2026 (een klant): bij precies een variant legt de kaartknop de
// variant in het mandje (kaartId), dus de kaart toont ook de variantprijs, niet
// een achtergebleven prijs op het hoofdproduct (kaart 1,95, mandje 1,75).
test('kaartprijs: bij een variant de prijs van die variant, want die gaat het mandje in', async ({ page }) => {
  await laad(page);
  const t = await page.evaluate(() => {
    const c = window.__factories.webshop();
    const product = { id: 10, price: '1.95', variants: [{ id: 11, price: '1.75' }] };
    // Hoofdproduct zonder prijs in deze categorie, de variant wel (koude blik).
    const zonder = { id: 20, price: null, variants: [{ id: 21, price: '4.50' }] };
    return [c.kaartPrijs(product), c.kaartId(product), c.kaartPrijs(zonder)];
  });
  expect([t[0].replace(/\s/g, ' '), t[1], t[2].replace(/\s/g, ' ')]).toEqual(['€ 1,75', 11, '€ 4,50']);
});
