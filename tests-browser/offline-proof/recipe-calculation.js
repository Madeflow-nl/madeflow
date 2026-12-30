// Pure proefport van de gepinde Python-engine; volledigheid/autorisatie volgen in de wrapper.
(() => {
  const { D, HALF_UP } = ProofDecimal;
  const ZERO = D('0'), ONE = D('1'), HUNDRED = D('100');
  const sourceHash = 'd4352c6cdadc961dff417e6b189941c9aa02a4532880c85124a3aa14456afab0';
  const optional = value => value === null ? null : D(value);
  const sum = values => values.reduce((total, value) => total.add(value), ZERO);
  const grams = value => value.quantize(2, HALF_UP);
  const isRest = node => node.role === 'basisdeeg' && node.percentage === null && node.amount_grams === null;
  class CalculationError extends Error {
    constructor(message) { super(message); this.name = 'CalculationError'; }
  }
  function decode(source, root, memo) {
    if (memo.has(source)) return memo.get(source);
    const node = { recipe_id: source.recipe_id, recipe_name: source.recipe_name,
      role: root ? null : source.role, prep_time_hours: root ? null : source.prep_time_hours,
      percentage: root ? null : optional(source.percentage), amount_grams: root ? null : optional(source.amount_grams),
      ingredients: source.ingredients.map(item => ({ ...item, percentage: optional(item.percentage),
        amount_grams: optional(item.amount_grams), cost_per_kg: optional(item.cost_per_kg ?? null) })), children: [] };
    memo.set(source, node);
    node.children = (root ? source.components : source.children).map(child => decode(child, false, memo));
    return node;
  }
  function componentResult(node, parentId, depth, ingredients = [], hydration = null) {
    return { recipe_name: node.recipe_name, recipe_id: node.recipe_id, role: node.role,
      prep_time_hours: node.prep_time_hours, ingredients, hydration, parent_recipe_id: parentId, depth };
  }
  function calculateIngredients(ingredients, flourWeight = null, scale = null) {
    const results = [];
    let flour = ZERO, water = ZERO;
    for (const item of ingredients) {
      let amount;
      if (flourWeight !== null) {
        if (item.percentage === null) continue;
        amount = item.percentage.div(HUNDRED).mul(flourWeight);
      } else if (scale !== null) {
        if (item.amount_grams === null) continue;
        amount = item.amount_grams.mul(scale);
      } else {
        if (item.amount_grams === null) continue;
        amount = item.amount_grams;
      }
      const weight = grams(amount);
      results.push({ ingredient_name: item.name, ingredient_id: item.ingredient_id,
        percentage: item.percentage, grams: weight, is_flour: item.is_flour, cost_per_kg: item.cost_per_kg, cost: null });
      if (item.is_flour) flour = flour.add(weight);
      if (item.category === 'vloeistof') water = water.add(weight);
    }
    return { ingredients: results, flour, water };
  }
  function percentageMode(ingredients, target, total) {
    const flourWeight = target.div(total.div(HUNDRED));
    return { ...calculateIngredients(ingredients, flourWeight), flourWeight, scale: null };
  }
  function gramMode(ingredients, others, target, hasRest) {
    if (hasRest) return { ...calculateIngredients(ingredients), flourWeight: null, scale: null };
    const total = sum(ingredients.map(item => item.amount_grams ?? ZERO))
      .add(sum(others.map(node => node.amount_grams ?? ZERO)));
    if (total.cmp(ZERO) <= 0) return { ingredients: [], flour: ZERO, water: ZERO, flourWeight: null, scale: null };
    const scale = target.div(total);
    return { ...calculateIngredients(ingredients, null, scale), flourWeight: null, scale };
  }
  function naturalTotal(node) {
    return sum(node.ingredients.map(item => item.amount_grams ?? ZERO)).add(sum(node.children.map(naturalTotal)));
  }
  function resolveTarget(node, flourWeight, scale) {
    if (flourWeight !== null && node.percentage !== null) return grams(node.percentage.div(HUNDRED).mul(flourWeight));
    if (node.amount_grams !== null) return scale !== null ? grams(node.amount_grams.mul(scale)) : node.amount_grams;
    if (node.percentage === null) {
      const natural = naturalTotal(node);
      if (natural.cmp(ZERO) > 0) return natural;
    }
    return null; // Bronfallback; de latere buitendeur weigert ontbrekende koppelingen.
  }
  function borrowRatios(rest, ingredients, target, visited) {
    if (!rest.length || ingredients.length || target.cmp(ZERO) <= 0) return null;
    const ratios = new Map();
    for (const node of rest) {
      const reference = calculateNode(node, target, null, 0, visited);
      const total = sum(reference.flatMap(component => component.ingredients.map(item => item.grams)));
      const mainFlour = sum(reference[0].ingredients.filter(item => item.is_flour).map(item => item.grams));
      if (mainFlour.cmp(ZERO) <= 0) return null;
      ratios.set(node, total.div(mainFlour)); // Python gebruikt id(comp), geen dataclasswaarde als sleutel.
    }
    return ratios;
  }
  function calculateRest(rest, target, knownTotal, parentId, depth, visited) {
    let results = [];
    for (const node of rest) {
      const remaining = target.sub(knownTotal);
      if (remaining.cmp(ZERO) <= 0) { results.push(componentResult(node, parentId, depth + 1)); continue; }
      results = results.concat(calculateNode(node, remaining, parentId, depth + 1, visited));
      knownTotal = knownTotal.add(remaining);
    }
    return results;
  }
  function calculateNode(node, target, parentId, depth, visited) {
    if (visited.has(node.recipe_id)) throw new CalculationError(`Cyclisch recept: ${node.recipe_id}`);
    const ancestors = new Set(visited);
    ancestors.add(node.recipe_id);
    const rest = node.children.filter(isRest), others = node.children.filter(child => !isRest(child));
    const ratios = borrowRatios(rest, node.ingredients, target, ancestors);
    let total = sum(node.ingredients.map(item => item.percentage ?? ZERO)).add(sum(others.map(child => child.percentage ?? ZERO)));
    if (ratios !== null) total = total.add(sum([...ratios.values()].map(value => value.mul(HUNDRED))));
    const mode = total.cmp(ZERO) > 0 ? percentageMode(node.ingredients, target, total)
      : gramMode(node.ingredients, others, target, rest.length > 0);
    const hydration = mode.flour.cmp(ZERO) > 0 ? mode.water.div(mode.flour).mul(HUNDRED).quantize(1, HALF_UP) : null;
    let results = [componentResult(node, parentId, depth, mode.ingredients, hydration)];
    let knownTotal = sum(mode.ingredients.map(item => item.grams));
    for (const child of others) {
      const childTarget = resolveTarget(child, mode.flourWeight, mode.scale);
      if (childTarget === null) continue;
      knownTotal = knownTotal.add(childTarget);
      results = results.concat(calculateNode(child, childTarget, node.recipe_id, depth + 1, ancestors));
    }
    return results.concat(calculateRest(rest, target, knownTotal, node.recipe_id, depth, ancestors));
  }
  function calculateComponents(payload) {
    if (!Number.isSafeInteger(payload.quantity)) throw new CalculationError('Aantal moet een veilig geheel getal zijn');
    const loss = ONE.add(D(payload.production_loss).div(HUNDRED)).mul(ONE.add(D(payload.bake_loss).div(HUNDRED)));
    const target = D(String(payload.quantity)).mul(D(payload.piece_weight)).mul(loss);
    return calculateNode(decode(payload, true, new WeakMap()), target, null, 0, new Set()).map(component => ({
      ...component, hydration: component.hydration?.toFixed(1) ?? null,
      ingredients: component.ingredients.map(item => ({ ...item, percentage: item.percentage?.toString() ?? null,
        grams: item.grams.toFixed(2), cost_per_kg: item.cost_per_kg?.toString() ?? null })),
    }));
  }
  globalThis.ProofRecipe = Object.freeze({ calculateComponents, CalculationError, sourceHash });
})();
