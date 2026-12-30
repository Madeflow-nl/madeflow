// Browser-unit-tests voor de toolbar-acties van het recept-detail
// 1-scherm (static/js/sheets/recipe-detail/actions.js): dupliceren
// volgt de redirect_url van de server (single source voor het doel),
// archiveren loopt door de confirm-gate en reset de dirty-vlaggen
// voor de navigatie (anders vuurt de unsaved-guard over een net
// gearchiveerd recept).
//
// Draait lokaal via playwright.unit.config.js (http-server + dynamic import).

const { test, expect } = require('@playwright/test');

// Bouwt een minimale component-context rond de mixin: gestubde
// navigatie, gemockte fetch, en window.showConfirm die de keuze
// van de bakker simuleert.
async function runAction(page, opts) {
  return page.evaluate(async (cfg) => {
    const mod = await import('/static/js/sheets/recipe-detail/actions.js');

    const calls = { fetch: [], navigatedTo: null, confirmOpts: null };
    window.fetch = async (url, init) => {
      calls.fetch.push({ url, method: init && init.method });
      return {
        ok: cfg.responseOk,
        status: cfg.responseOk ? 200 : 400,
        json: async () => cfg.responseData,
      };
    };
    window.showConfirm = (confirmOpts) => {
      calls.confirmOpts = { title: confirmOpts.title, desc: confirmOpts.desc };
      if (cfg.userConfirms) confirmOpts.onConfirm();
    };

    const ctx = Object.assign({}, mod.actionsMixin, {
      recipeId: cfg.recipeId,
      recipeName: 'Zondagsbrood',
      isDirty: true,
      prodDirty: true,
      _navigate: (url) => { calls.navigatedTo = url; },
    });

    await ctx[cfg.action]();
    // confirmArchiveRecipe is sync; het archive-POST erachter niet.
    await new Promise((r) => setTimeout(r, 0));

    return {
      calls,
      isDirty: ctx.isDirty,
      prodDirty: ctx.prodDirty,
      isDuplicating: ctx.isDuplicating,
    };
  }, opts);
}

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('dupliceren: POST naar duplicate-endpoint en navigeert naar de redirect_url van de server', async ({ page }) => {
  const r = await runAction(page, {
    action: 'duplicateRecipe',
    recipeId: 100,
    responseOk: true,
    responseData: { id: 200, name: 'Zondagsbrood (kopie)', redirect_url: '/recipes/sheet/200/' },
  });

  expect(r.calls.fetch).toHaveLength(1);
  expect(r.calls.fetch[0].url).toBe('/recipes/api/recipes/100/duplicate/');
  expect(r.calls.fetch[0].method).toBe('POST');
  expect(r.calls.navigatedTo).toBe('/recipes/sheet/200/'); // exact wat de server zegt
  expect(r.isDuplicating).toBe(false);
});

test('dupliceren: serverfout navigeert NIET en laat de knop weer los', async ({ page }) => {
  const r = await runAction(page, {
    action: 'duplicateRecipe',
    recipeId: 100,
    responseOk: false,
    responseData: { error: 'Recipe not found' },
  });

  expect(r.calls.navigatedTo).toBeNull();
  expect(r.isDuplicating).toBe(false);
});

test('dupliceren: zonder recipeId (nieuw recept) gebeurt er niets', async ({ page }) => {
  const r = await runAction(page, {
    action: 'duplicateRecipe',
    recipeId: null,
    responseOk: true,
    responseData: {},
  });

  expect(r.calls.fetch).toHaveLength(0);
  expect(r.calls.navigatedTo).toBeNull();
});

test('archiveren: confirm-gate eerst; bij akkoord POST + dirty-reset + naar de lijst', async ({ page }) => {
  const r = await runAction(page, {
    action: 'confirmArchiveRecipe',
    recipeId: 100,
    userConfirms: true,
    responseOk: true,
    responseData: { id: 100, name: 'Zondagsbrood' },
  });

  expect(r.calls.confirmOpts.desc).toContain('Zondagsbrood');
  expect(r.calls.fetch).toHaveLength(1);
  expect(r.calls.fetch[0].url).toBe('/recipes/api/recipes/100/archive/');
  expect(r.isDirty).toBe(false);
  expect(r.prodDirty).toBe(false);
  expect(r.calls.navigatedTo).toBe('/recipes/');
});

test('archiveren: annuleren in de confirm doet geen enkele call', async ({ page }) => {
  const r = await runAction(page, {
    action: 'confirmArchiveRecipe',
    recipeId: 100,
    userConfirms: false,
    responseOk: true,
    responseData: {},
  });

  expect(r.calls.confirmOpts).not.toBeNull();
  expect(r.calls.fetch).toHaveLength(0);
  expect(r.calls.navigatedTo).toBeNull();
  expect(r.isDirty).toBe(true); // niets gereset
});

test('archiveren: serverfout navigeert niet en reset de dirty-vlaggen niet', async ({ page }) => {
  const r = await runAction(page, {
    action: 'confirmArchiveRecipe',
    recipeId: 100,
    userConfirms: true,
    responseOk: false,
    responseData: { error: 'Recipe not found' },
  });

  expect(r.calls.navigatedTo).toBeNull();
  expect(r.isDirty).toBe(true);
  expect(r.prodDirty).toBe(true);
});
