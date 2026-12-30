// Browser-unit-tests voor de variant-van-deeg-flow op het recept-detail
// 1-scherm (static/js/sheets/common/basisdeeg_actions.js, verhuisd uit
// recipe-sheet/ in Fase 2 COMMIT_12). Bewaakt het sheet-contract op de
// detail-component: hasBasisdeeg leest de source-vlag van de hoofddeeg-
// kaart via hoofddeegCard(), de zoeker filtert op koppelbare recepten,
// en koppelen/ontkoppelen raken exact de C7-endpoints.

const { test, expect } = require('@playwright/test');

// Minimale detail-context rond de mixin: hoofddeegCard-alias zoals de
// component hem levert, gemockte fetch, showConfirm-stub.
async function runVariant(page, cfg) {
  return page.evaluate(async (opts) => {
    const mod = await import('/static/js/sheets/common/basisdeeg_actions.js');

    const calls = { fetch: [], confirmShown: false };
    window.fetch = async (url, init) => {
      calls.fetch.push({ url, method: init && init.method, body: init && init.body });
      return {
        ok: opts.responseOk !== false,
        status: opts.responseOk === false ? 400 : 200,
        json: async () => (opts.responseData || {}),
      };
    };
    window.showConfirm = (confirmOpts) => {
      calls.confirmShown = true;
      if (opts.userConfirms) confirmOpts.onConfirm();
    };

    const hoofddeeg = { type: 'hoofddeeg', source: opts.source || null };
    const ctx = Object.assign({}, mod.basisdeegActionsMixin, {
      recipeId: opts.recipeId,
      hoofddeegCard: () => hoofddeeg,
    });

    if (opts.action === 'open') {
      ctx.openVariantDialog();
    } else if (opts.action === 'search') {
      await ctx.searchBasisSource(opts.query);
    } else if (opts.action === 'select') {
      ctx.basisdeegModalOpen = true;
      await ctx.selectBasisSource(opts.recipe);
    } else if (opts.action === 'ontkoppel') {
      ctx.ontkoppelBasisdeeg();
      await new Promise((r) => setTimeout(r, 0));
    }

    return {
      calls,
      modalOpen: ctx.basisdeegModalOpen,
      results: ctx.basisdeegResults,
      busy: ctx.basisdeegBusy,
      hasBasisdeeg: ctx.hasBasisdeeg(),
    };
  }, cfg);
}

test.beforeEach(async ({ page }) => {
  await page.goto('/static/js/sheets/');
});

test('openVariantDialog: opent zonder koppeling, weigert met bestaande koppeling', async ({ page }) => {
  const zonder = await runVariant(page, { action: 'open', recipeId: 4, source: null });
  expect(zonder.hasBasisdeeg).toBe(false);
  expect(zonder.modalOpen).toBe(true);

  const met = await runVariant(page, {
    action: 'open', recipeId: 3, source: { recipeName: 'Liberté Hoofddeeg' },
  });
  expect(met.hasBasisdeeg).toBe(true);
  expect(met.modalOpen).toBe(false); // guard: geen tweede koppeling bovenop
});

test('searchBasisSource: alleen bestaande recepten, nooit zichzelf of ingredient-hits', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'search', recipeId: 4, query: 'des',
    responseData: [
      { type: 'recipe', id: 1, name: 'Roggedesem' },
      { type: 'recipe', id: 4, name: 'Focaccia' },          // zichzelf: eruit
      { type: 'ingredient', id: 9, name: 'Desembloem' },     // ingredient: eruit
      { type: 'recipe', id: null, is_new: true, name: 'x' }, // nieuw-suggestie: eruit
    ],
  });

  expect(r.results).toHaveLength(1);
  expect(r.results[0].id).toBe(1);
});

test('searchBasisSource: onder 2 tekens geen call, lege lijst', async ({ page }) => {
  const r = await runVariant(page, { action: 'search', recipeId: 4, query: 'd' });
  expect(r.calls.fetch).toHaveLength(0);
  expect(r.results).toHaveLength(0);
});

test('selectBasisSource: eerst het plan, dan POST link-basisdeeg in rest-gewicht-modus en modal dicht', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'select', recipeId: 4, recipe: { id: 1, name: 'Roggedesem' },
    responseData: { plan: { gebleven: [], vervallen: [] } },
  });

  expect(r.calls.fetch).toHaveLength(2);
  expect(JSON.parse(r.calls.fetch[0].body)).toEqual({ source_recipe_id: 1, alleen_plan: true });
  expect(r.calls.fetch[1].url).toBe('/recipes/api/recipes/4/link-basisdeeg/');
  expect(JSON.parse(r.calls.fetch[1].body)).toEqual({ source_recipe_id: 1, mode: 'rest_gewicht' });
  expect(r.modalOpen).toBe(false);
  expect(r.busy).toBe(false);
});

test('selectBasisSource: nette 400 van de buitendeur laat de modal open (geen stille mislukking)', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'select', recipeId: 4, recipe: { id: 1, name: 'Roggedesem' },
    responseOk: false, responseData: { error: 'Cyclische koppeling' },
  });

  expect(r.modalOpen).toBe(true); // bakker kan een ander deeg kiezen
  expect(r.busy).toBe(false);
});

test('ontkoppelBasisdeeg: confirm-gate, bij akkoord POST ontkoppel-endpoint', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'ontkoppel', recipeId: 3, userConfirms: true,
    source: { recipeName: 'Liberté Hoofddeeg' },
    responseData: { ok: true },
  });

  expect(r.calls.confirmShown).toBe(true);
  expect(r.calls.fetch).toHaveLength(1);
  expect(r.calls.fetch[0].url).toBe('/recipes/api/recipes/3/ontkoppel-basisdeeg/');
});

test('ontkoppelBasisdeeg: zonder koppeling gebeurt er niets (guard)', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'ontkoppel', recipeId: 4, userConfirms: true, source: null,
  });

  expect(r.calls.confirmShown).toBe(false);
  expect(r.calls.fetch).toHaveLength(0);
});

// R13a, tekst uit het UI-anker (akkoord productowner 8 dec, 1a): wat weggaat en wat blijft, vóór koppelen.
test('koppelMelding: de tekst uit het UI-anker, delen zonder namen vallen weg', async ({ page }) => {
  const uit = await page.evaluate(async () => {
    const mod = await import('/static/js/sheets/common/basisdeeg_actions.js');
    return {
      leeg: mod.koppelMelding({ bron: 'Wit' }, 'Wit'),
      alles: mod.koppelMelding({
        weg_meel: ['Tarwebloem'], weg_dubbel: ['Water', 'Zout'], weg_subrecepten: ['Poolish'],
        blijft: [{ naam: 'Rozijnen', percentage: '20.00' }, { naam: 'Noten', percentage: '12.50' }],
      }, 'Wit'),
      meel: mod.koppelMelding({ weg_meel: ['Tarwebloem'] }, 'Wit'),
      regels: mod.koppelMelding({ weg_dubbel: ['Water'], weg_zonder_pct: ['Toerboter'] }, 'Wit'),
    };
  });

  expect(uit.leeg).toBe('');
  expect(uit.alles).toBe(
    'Wit wordt het basisdeeg. Je eigen meel (Tarwebloem) en de regels die het basisdeeg al heeft '
    + "(Water, Zout, Poolish) gaan weg. Je extra's (Rozijnen 20 %, Noten 12,5 %) blijven, als % van "
    + 'het meel van het basisdeeg.',
  );
  expect(uit.meel).toBe('Wit wordt het basisdeeg. Je eigen meel (Tarwebloem) gaat weg.');
  expect(uit.regels).toContain('De regels die het basisdeeg al heeft (Water) gaan weg.');
  expect(uit.regels).toContain('Vervallen: Toerboter.');
});

// R13a: de melding komt vóór het koppelen, in de bevestiging (besluit 3a, 5 dec 2026).
test('selectBasisSource: toont vooraf wat weggaat en koppelt pas na bevestigen', async ({ page }) => {
  const uit = await page.evaluate(async () => {
    const mod = await import('/static/js/sheets/common/basisdeeg_actions.js');
    const gezien = { toasts: [], bevestig: null, posts: [] };
    window.showToast = (soort, tekst) => gezien.toasts.push([soort, tekst]);
    window.showConfirm = (o) => { gezien.bevestig = [o.title, o.desc, o.confirmText]; window.__koppel = o.onConfirm(); };
    window.fetch = async (url, init) => {
      gezien.posts.push(JSON.parse(init.body));
      return { ok: true, status: 200, json: async () => ({ plan: { bron: 'Viennoiseriedeeg', weg_dubbel: ['Toerboter'] } }) };
    };
    window.setTimeout = () => 0; // geen herlaad in de test
    const ctx = Object.assign({}, mod.basisdeegActionsMixin, {
      recipeId: 4, hoofddeegCard: () => ({ type: 'hoofddeeg', source: null }), basisdeegModalOpen: true,
    });
    await ctx.selectBasisSource({ id: 1, name: 'Viennoiseriedeeg' });
    await window.__koppel;
    return gezien;
  });

  expect(uit.bevestig).toEqual([
    'Koppel aan bestaand deeg…',
    'Viennoiseriedeeg wordt het basisdeeg. De regels die het basisdeeg al heeft (Toerboter) gaan weg.',
    'Koppelen',
  ]);
  expect(uit.posts.map((p) => !!p.alleen_plan)).toEqual([true, false]);
  expect(uit.toasts[0][0]).toBe('success');
});

test('selectBasisSource: een variant als basisdeeg wordt geweigerd vóór er iets gebeurt', async ({ page }) => {
  const r = await runVariant(page, {
    action: 'select', recipeId: 4, recipe: { id: 1, name: 'Rozijnenbol' },
    responseData: { plan: { fout: '**Rozijnenbol** is zelf een variant van **Wit**. Kies **Wit** als basisdeeg.' } },
  });
  expect(r.calls.fetch).toHaveLength(1);
  expect(r.calls.confirmShown).toBe(false);
  expect(r.modalOpen).toBe(true);
});
