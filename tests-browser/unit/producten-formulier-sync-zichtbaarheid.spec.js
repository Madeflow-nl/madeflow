// Pain Sportif (10 dec 2026): na "Sync nu" in het productformulier en opslaan stond een
// kassa-alleen-product weer in de webshop. Het formulier stuurt bij opslaan het hele product
// mee; een veld dat het niet eerst uit het product laadt, gaat terug naar de beginwaarde.
// Deze spec speelt de hele weg na (laden, Sync nu, opslaan) en bewaakt de soort fout:
// elk veld dat save.js meestuurt, moet init.js uit het product laden.

const { test, expect } = require('@playwright/test');

test('verborgen product blijft verborgen na Sync nu en opslaan', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const payload = await page.evaluate(async () => {
    const { InitMixin } = await import('/static/js/products-form/init.js');
    const { DialogsMixin } = await import('/static/js/products-form/dialogs.js');
    const { SaveMixin } = await import('/static/js/products-form/save.js');
    const mixins = Object.assign({}, InitMixin, DialogsMixin, SaveMixin);
    window.showToast = () => {};
    window.gettext = (s) => s;
    const basis = {
      product: {}, prices: [], variants: [], options: [], errors: {},
      productId: 2605, isNew: false, btwRate: 0.09, voorraadActief: false,
      syncData: {
        ingredients_text: 'tarwebloem, water, zout',
        allergens: ['gluten'],
        nutrition_per_100g: null,
      },
      syncIngredients: true, syncAllergens: true, syncNutrition: false, syncGewicht: false,
      syncRecipeId: null,
    };
    const vorm = new Proxy(basis, {
      get: (t, k) => (k in t ? t[k] : (k in mixins ? mixins[k] : () => {})),
      set: (t, k, v) => { t[k] = v; return true; },
    });
    window.fetch = async () => ({
      ok: true,
      json: async () => ({
        id: 2605, name: 'Pain Sportif', vat_category: 2, hide_from_webshop: true, is_active: true,
      }),
    });
    mixins._loadProduct.call(vorm);
    await new Promise((r) => setTimeout(r, 50));

    mixins.confirmSync.call(vorm);

    let verstuurd = null;
    window.fetch = async (url, opts) => {
      if (opts && (opts.method === 'PATCH' || opts.method === 'POST') && !verstuurd) {
        verstuurd = JSON.parse(opts.body);
      }
      return { ok: true, json: async () => ({ id: 2605 }) };
    };
    try { mixins.save.call(vorm); } catch (e) { /* alleen de payload telt */ }
    await new Promise((r) => setTimeout(r, 50));
    return verstuurd;
  });

  expect(payload).not.toBeNull();
  expect(payload.ingredients_text).toBe('tarwebloem, water, zout');
  expect(payload.hide_from_webshop).toBe(true);
  expect(payload.is_active).toBe(true);
});

test('elk productveld dat het formulier opslaat, laadt het ook uit het product', async ({ page }) => {
  await page.goto('/static/js/sheets/');
  const ontbreekt = await page.evaluate(async () => {
    const tekst = async (pad) => (await fetch(pad)).text();
    const save = await tekst('/static/js/products-form/save.js');
    const init = await tekst('/static/js/products-form/init.js');
    const verstuurd = new Set([...save.matchAll(/this\.product\.(\w+)/g)].map((m) => m[1]));
    const geladen = new Set([...init.matchAll(/product\.(\w+)\s*=[^=]/g)].map((m) => m[1]));
    return [...verstuurd].filter((v) => !geladen.has(v)).sort();
  });

  expect(ontbreekt).toEqual([]);
});
