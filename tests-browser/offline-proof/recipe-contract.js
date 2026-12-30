// Begrensde complete proefinvoer. Scopevergelijking is geen productie-authenticatie.
(() => {
  const { D } = ProofDecimal;
  class RecipeInputError extends Error {
    constructor(message) { super(message); this.name = 'RecipeInputError'; }
  }
  const fail = message => { throw new RecipeInputError(message); };
  const object = value => value && typeof value === 'object' && !Array.isArray(value);
  const text = value => typeof value === 'string' && value.length > 0 && value.length <= 256;
  const identity = value => Number.isSafeInteger(value) && value > 0;
  function decimal(value, nullable = false, positive = false) {
    if (nullable && value === null) return;
    if (typeof value !== 'string') fail('Decimale tekst ontbreekt');
    try { if (D(value).cmp('0') < (positive ? 1 : 0)) fail('Ongeldige hoeveelheid'); }
    catch { fail('Ongeldige hoeveelheid'); }
  }
  function sameScope(actual, expected) {
    return object(actual) && object(expected) && ['tenant', 'actor', 'workspace'].every(key =>
      typeof expected[key] === 'string' && /^[a-z0-9-]{1,80}$/.test(expected[key]) && actual[key] === expected[key]);
  }
  function ingredient(item) {
    if (!object(item) || !identity(item.ingredient_id) || !text(item.name)
      || typeof item.is_flour !== 'boolean' || !text(item.category) || typeof item.allergen_free !== 'boolean'
      || !Array.isArray(item.allergens) || item.allergens.length > 64) fail('Onvolledig ingrediënt');
    for (const code of item.allergens) if (!text(code)) fail('Onvolledig ingrediënt');
    decimal(item.percentage, true); decimal(item.amount_grams, true); decimal(item.cost_per_kg, true);
    if (item.percentage === null && item.amount_grams === null) fail('Ingrediënthoeveelheid ontbreekt');
    for (const field of ['energy_kj', 'fat', 'saturated_fat', 'carbohydrates', 'sugars', 'protein', 'salt']) {
      if (Object.hasOwn(item, field)) decimal(item[field], true);
    }
  }
  const nodeKey = (recipeId, parentId, depth) => JSON.stringify([recipeId, parentId, depth]);
  function validateTree(root) {
    const ordered = [];
    let nodes = 0, ingredients = 0;
    function visit(node, parentId, depth, ancestors) {
      if (++nodes > 128 || depth > 8) fail('Proefboom te groot');
      if (!object(node) || !identity(node.recipe_id) || !text(node.recipe_name)
        || !Array.isArray(node.ingredients)) fail('Onvolledig recept');
      if (ancestors.has(node.recipe_id)) fail('Cyclisch recept');
      const children = depth === 0 ? node.components : node.children;
      if (!Array.isArray(children) || children.length > 128) fail('Componenten ontbreken');
      for (const child of children) if (!object(child)) fail('Componenten ontbreken');
      if (depth > 0) {
        if (!text(node.role) || !(node.prep_time_hours === null
          || (Number.isSafeInteger(node.prep_time_hours) && node.prep_time_hours >= 0))) fail('Componentmetadata ontbreekt');
        decimal(node.percentage, true); decimal(node.amount_grams, true);
      }
      ingredients += node.ingredients.length;
      if (ingredients > 1024 || (!node.ingredients.length && !children.length)) fail('Ingrediënten ontbreken');
      for (const item of node.ingredients) ingredient(item);
      ordered.push({ node, key: nodeKey(node.recipe_id, parentId, depth) });
      const path = new Set(ancestors); path.add(node.recipe_id);
      const rest = child => object(child) && child.role === 'basisdeeg'
        && child.percentage === null && child.amount_grams === null;
      for (const child of [...children.filter(child => !rest(child)), ...children.filter(rest)]) {
        visit(child, node.recipe_id, depth + 1, path);
      }
    }
    visit(root, null, 0, new Set());
    return ordered;
  }
  function checkIngredients(node, result) {
    if (result.depth > 0 && node.children.length === 0 && !result.ingredients.length && node.role === 'basisdeeg'
      && node.percentage === null && node.amount_grams === null) return; // Bronregel: restgewicht kan nul zijn.
    const canonical = value => value === null ? null : D(value).toString();
    const key = (id, name, percentage, flour, cost) => JSON.stringify([id, name, canonical(percentage), flour, canonical(cost)]);
    const counts = new Map();
    for (const item of result.ingredients) {
      const id = key(item.ingredient_id, item.ingredient_name, item.percentage, item.is_flour, item.cost_per_kg);
      counts.set(id, (counts.get(id) || 0) + 1);
    }
    const positive = item => [item.percentage, item.amount_grams].some(value => value !== null && D(value).cmp('0') > 0);
    // Positieve voorkomens eerst; een gelijk nulvoorkomen mag niet hun dekking verbruiken.
    for (const item of [...node.ingredients.filter(positive), ...node.ingredients.filter(item => !positive(item))]) {
      const id = key(item.ingredient_id, item.name, item.percentage, item.is_flour, item.cost_per_kg);
      if (counts.get(id) > 0) counts.set(id, counts.get(id) - 1);
      else if (positive(item)) fail('Niet ieder positief ingrediënt kon worden berekend');
    }
    if ([...counts.values()].some(count => count !== 0)) fail('Onverwacht ingrediëntresultaat');
  }
  function calculate(envelope, expectedScope) {
    if (!object(envelope) || !sameScope(envelope.scope, expectedScope)
      || envelope.schema !== 'recipe-proof-v1' || envelope.rules !== ProofRecipe.sourceHash
      || envelope.units !== 'g' || envelope.complete !== true) fail('Scope, regels, eenheid of volledigheid wijkt af');
    const payload = envelope.payload;
    if (!object(payload) || payload.tenant_slug !== expectedScope.tenant
      || !identity(payload.quantity)) fail('Ongeldige receptinvoer');
    decimal(payload.piece_weight, false, true); decimal(payload.production_loss); decimal(payload.bake_loss);
    const ordered = validateTree(payload);
    let components;
    try { components = ProofRecipe.calculateComponents(payload); }
    catch { fail('Recept valt buiten het bewezen rekenbereik'); }
    if (components.length !== ordered.length) fail('Niet iedere recepttak kon worden berekend');
    for (const [index, component] of components.entries()) {
      const { node, key } = ordered[index];
      if (nodeKey(component.recipe_id, component.parent_recipe_id, component.depth) !== key) fail('Onverwachte rekenuitkomst');
      checkIngredients(node, component);
    }
    return { rules: envelope.rules, units: 'g', components };
  }
  globalThis.RecipeProof = Object.freeze({ calculate, RecipeInputError });
})();
