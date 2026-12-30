const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { recipeOracle } = require('./recipe-oracle');
const scope = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' };
let oracle;
const rules = 'd4352c6cdadc961dff417e6b189941c9aa02a4532880c85124a3aa14456afab0';
const envelope = payload => ({ schema: 'recipe-proof-v1', rules, units: 'g', complete: true, scope, payload });
test.use({ assets: Object.fromEntries(['decimal', 'recipe-calculation', 'recipe-contract', 'storage'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')])) });
test.beforeAll(() => { oracle = recipeOracle(); expect(oracle.cases).toHaveLength(36); });

test('alle complete positieve referenties rekenen onder dezelfde scope en gramregel na koude start', async ({ harness: h }) => {
  const context = await h.open();
  await prepare(context, h.url);
  await closeProcess(context);
  await h.stop();
  const page = await (await h.open('prepared', true)).newPage();
  await page.goto(h.url + '/orders' + SCOPE);
  const cases = oracle.cases.filter(item => !item.expected.error && item.input.quantity > 0);
  expect(cases).toHaveLength(31);
  const actual = await page.evaluate(({ inputs, scope }) => inputs.map(input => RecipeProof.calculate(input, scope)),
    { inputs: cases.map(item => envelope(item.input)), scope });
  expect(actual).toEqual(cases.map(item => ({ rules, units: 'g', components: item.expected.components })));
});

test('onvolledige, cyclische, vreemde of ongeldige receptinvoer geeft geen nuluitkomst en bewaart pending', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const input = envelope(oracle.cases.find(item => item.id === 'pct-starter-q1').input);
  const result = await page.evaluate(async ({ input, scope }) => {
    const store = await ProofStore.open(scope);
    await store.begin('base-1', 1, 1);
    await store.append('base-1', [{ id: 'order-1', data: { quantity: 10 } }]);
    await store.seal('base-1'); await store.activate('base-1', null);
    await store.edit('order-1', 'base-1', 0, 'operation-1', { quantity: 12 });
    const before = await store.pending(), errors = [], messages = [];
    const changes = [e => { e.scope.tenant = 'tenant-b'; }, e => { e.scope.actor = 'actor-b'; },
      e => { e.scope.workspace = 'workspace-b'; }, e => { e.payload.tenant_slug = 'tenant-b'; },
      e => { e.schema = 'unknown'; }, e => { e.rules = '0'.repeat(64); }, e => { e.units = 'kg'; },
      e => { e.complete = false; }, e => { e.payload.quantity = 0; }, e => { e.payload.quantity = 1.5; },
      e => { e.payload.piece_weight = 'NaN'; }, e => { e.payload.production_loss = '-1'; },
      e => { delete e.payload.ingredients[0].percentage; }, e => { e.payload.ingredients[0].amount_grams = -1; },
      e => { delete e.payload.components[0].ingredients; }, e => { e.payload.components[0].percentage = null; },
      e => { e.payload.components[0].recipe_id = e.payload.recipe_id; },
      e => { e.payload.components[0].ingredients[0].ingredient_id = ['1']; },
      e => { e.payload.components[0].ingredients[0].cost_per_kg = 'Infinity'; },
      e => { e.payload.components[0].children.push(e.payload.components[0]); },
      e => { e.payload.components = new Array(1001).fill(e.payload.components[0]); },
      e => { e.payload.ingredients.push({ ...e.payload.ingredients[0], ingredient_id: 999,
        percentage: null, amount_grams: '10' }); },
      e => {
        const originalChild = structuredClone(e.payload.components[0]);
        const own = { ...e.payload.ingredients[0], percentage: null, amount_grams: '10' };
        e.payload.ingredients = [];
        e.payload.components = [{ ...originalChild, role: 'basisdeeg', percentage: null, amount_grams: null,
          ingredients: [own], children: [{ ...originalChild, recipe_id: 300, percentage: '50' }] }];
      },
      e => {
        e.payload.ingredients = [{ ...e.payload.ingredients[0], percentage: null, amount_grams: '10' }];
        e.payload.role = 'basisdeeg'; e.payload.percentage = null; e.payload.amount_grams = null;
      },
      e => { e.payload.components[0].percentage = '0'; e.payload.components[0].children.push({
        ...structuredClone(e.payload.components[0]), recipe_id: e.payload.recipe_id }); },
    ];
    for (const mutate of changes) {
      const copy = structuredClone(input); mutate(copy);
      try {
        RecipeProof.calculate(copy, scope);
        await store.edit('order-1', 'base-1', 1, 'should-never-save', { quantity: 99 });
        errors.push('accepted'); messages.push('accepted');
      } catch (error) { errors.push(error.name); messages.push(error.message); }
    }
    const after = await store.pending(), current = await store.read('order-1'); store.close();
    return { errors, messages, unchanged: JSON.stringify(before) === JSON.stringify(after), current };
  }, { input, scope });
  expect(result.errors).toEqual(new Array(25).fill('RecipeInputError'));
  expect(result.messages.slice(21, 24)).toEqual(new Array(3).fill('Niet ieder positief ingrediënt kon worden berekend'));
  expect(result.unchanged).toBe(true);
  expect(result.current.value).toEqual({ quantity: 12 });
  expect(result.current.localRevision).toBe(1);
});

test('proeflimieten zijn inclusief op de grens en onbruikbare boomtakken blijven expliciet geweigerd', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const input = envelope(oracle.cases.find(item => item.id === 'gram-q1').input);
  const result = await page.evaluate(({ input, scope }) => {
    const ingredient = { ...input.payload.ingredients[0], amount_grams: '1' };
    const node = id => ({ recipe_id: id, recipe_name: `kind-${id}`, role: 'voorbereiding',
      prep_time_hours: null, percentage: null, amount_grams: '1', ingredients: [ingredient], children: [] });
    const root = () => { const e = structuredClone(input); e.payload.ingredients = []; e.payload.piece_weight = '1'; return e; };
    const depth = n => {
      const e = root(); let children = e.payload.components;
      for (let i = 1; i <= n; i++) { const child = node(1000 + i); children.push(child);
        if (i < n) child.ingredients = []; children = child.children; }
      return e;
    };
    const width = n => { const e = root(); e.payload.piece_weight = String(n);
      e.payload.components = Array.from({ length: n }, (_, i) => node(1000 + i)); return e; };
    const ingredients = n => { const e = root(); e.payload.piece_weight = String(n);
      e.payload.ingredients = Array.from({ length: n }, () => ({ ...ingredient })); return e; };
    const accepted = [RecipeProof.calculate(depth(8), scope).components.length,
      RecipeProof.calculate(width(127), scope).components.length,
      RecipeProof.calculate(ingredients(1024), scope).components[0].ingredients.length];
    const rejected = [depth(9), width(128), ingredients(1025)];
    const emptyRest = root(); emptyRest.payload.ingredients = [{ ...ingredient, amount_grams: '2' }];
    emptyRest.payload.components = [{ ...node(2000), role: 'basisdeeg', amount_grams: null, children: [node(2001)] }];
    rejected.push(emptyRest);
    const sparse = ingredients(1); delete sparse.payload.ingredients[0]; rejected.push(sparse);
    const sparseComponents = ingredients(1); sparseComponents.payload.components = new Array(1); rejected.push(sparseComponents);
    const sparseChildren = width(1); sparseChildren.payload.components[0].children = new Array(1); rejected.push(sparseChildren);
    const sparseAllergens = ingredients(1); sparseAllergens.payload.ingredients[0].allergens = new Array(1); rejected.push(sparseAllergens);
    const badBoolean = ingredients(1); badBoolean.payload.ingredients[0].is_flour = 'true'; rejected.push(badBoolean);
    const badNutrition = width(1); badNutrition.payload.components[0].ingredients[0].energy_kj = 'NaN'; rejected.push(badNutrition);
    const badPrep = width(1); badPrep.payload.components[0].prep_time_hours = -1; rejected.push(badPrep);
    const wrongComplete = width(1); wrongComplete.complete = 'true'; rejected.push(wrongComplete);
    const errors = rejected.map(e => {
      try { RecipeProof.calculate(e, scope); return 'accepted'; } catch (error) { return error.name; }
    });
    let missingScope;
    try { RecipeProof.calculate(ingredients(1)); } catch (error) { missingScope = error.name; }
    return { accepted, errors, missingScope };
  }, { input, scope });
  expect(result).toEqual({ accepted: [9, 128, 1024], errors: new Array(12).fill('RecipeInputError'), missingScope: 'RecipeInputError' });
});
