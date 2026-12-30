// Browser-unit-test voor de teksten van de gedeelde productkiezer in de paginataal (BO02T043):
// static/js/product-picker.js. NL blijft woordelijk gelijk (ook zonder catalogus); een andere
// taal krijgt de teksten uit de catalogus, categorienamen van de bakkerij blijven staan.

const { test, expect } = require('@playwright/test');

const EN = { 'Losse verkoop': 'Open sale', Alles: 'All' };
const EN_CTX = { 'btw-niveau': { Geen: 'None', Laag: 'Low', Hoog: 'High' } };

async function teksten(page, catalogus) {
  await page.goto('/');
  await page.evaluate(([catalogus, ctx]) => {
    if (catalogus) {
      window.django = {
        gettext: (s) => catalogus[s] || s,
        pgettext: (c, s) => (ctx[c] && ctx[c][s]) || s,
      };
    }
  }, [catalogus, EN_CTX]);
  await page.addScriptTag({ url: '/static/js/product-picker.js' });
  return page.evaluate(() => {
    const p = window.productPicker({});
    p.categories = [{ slug: 'brood', name: 'Brood' }];
    p._freeLineConfig = { loaded: true, vat_categories: [{ id: 1 }] };
    const alles = p.activeCategoryName;
    p.activeCategory = 'brood';
    const eigen = p.activeCategoryName;
    return {
      niveaus: [0, 0.09, 0.21].map((r) => p._btwLevel(r)),
      tabs: p.displayCategories.map((c) => c.name),
      label: [(p.freeDescription = '', p._freeLabel()), (p.freeDescription = 'Statiegeld', p._freeLabel())],
      alles,
      eigen,
    };
  });
}

test('BO02T043 NL zonder catalogus: woordelijk gelijk', async ({ page }) => {
  expect(await teksten(page, null)).toEqual({
    niveaus: ['Geen', 'Laag', 'Hoog'],
    tabs: ['Brood', 'Losse verkoop'],
    label: ['Losse verkoop', 'Statiegeld'],
    alles: 'Alles',
    eigen: 'Brood',
  });
});

test('BO02T043 EN uit de catalogus: namen van de bakkerij blijven staan', async ({ page }) => {
  expect(await teksten(page, EN)).toEqual({
    niveaus: ['None', 'Low', 'High'],
    tabs: ['Brood', 'Open sale'],
    label: ['Open sale', 'Statiegeld'],
    alles: 'All',
    eigen: 'Brood',
  });
});

// NL-23g: de kiezer toont prijzen via de gedeelde hulp (static/js/backoffice/bedrag.js). De kassa
// laadt dezelfde kiezer zonder die hulp en houdt daar zijn eigen notatie.
async function prijzen(page, lang, metHulp) {
  await page.goto('/');
  await page.evaluate((lang) => document.documentElement.setAttribute('lang', lang), lang);
  if (metHulp) await page.addScriptTag({ url: '/static/js/backoffice/bedrag.js' });
  await page.addScriptTag({ url: '/static/js/product-picker.js' });
  return page.evaluate(() => {
    const p = window.productPicker({});
    const uit = { prijs: [1128.55, -1128.55, 4.5, 0].map((v) => p.formatPrice(v)), los: [] };
    p.freeAmountStr = '1128,55';
    p.freeQty = 2;
    uit.los.push(p.freeLineTotal, p.freeLineTotalText);
    return uit;
  });
}

test('NL-23g NL met de hulp: duizendpunt en minteken vooraan', async ({ page }) => {
  const u = await prijzen(page, 'nl', true);
  expect(u.prijs).toEqual(['€ 1.128,55', '-€ 1.128,55', '€ 4,50', '€ 0,00']);
  expect(u.los).toEqual([2257.1, '= € 2.257,10']);
});

test('NL-23g EN en FR met de hulp: de kiezer volgt de paginataal', async ({ page }) => {
  expect((await prijzen(page, 'en', true)).prijs.slice(0, 2)).toEqual(['€1,128.55', '-€1,128.55']);
  const fr = await prijzen(page, 'fr', true);
  expect(fr.prijs.slice(0, 2)).toEqual(['1\u00a0128,55\u00a0€', '-1\u00a0128,55\u00a0€']);
  expect(fr.los[1]).toBe('= 2\u00a0257,10\u00a0€');
});

test('NL-23g zonder de hulp (kassa): de notatie van de kassa blijft letterlijk gelijk', async ({ page }) => {
  for (const lang of ['nl', 'en']) {
    const u = await prijzen(page, lang, false);
    expect(u.prijs).toEqual(['€1128,55', '€-1128,55', '€4,50', '€0,00']);
    expect(u.los).toEqual([2257.1, '= € 2257.10']);
  }
});
