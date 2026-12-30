const { runOracle } = require('./oracle');
function recipeOracle() {
  return runOracle({ entry: 'tests/offline_proof/recipe_examples.py', schema: 'recipe-proof-v1', modules: [
    { name: 'recipes.services.calc.errors', path: 'recipes/services/calc/errors.py',
      sha256: '8a229588c81805137734ea20121355dac725559553dcf4ea9b5a8f4169234404' },
    { name: 'recipes.services.calc.types', path: 'recipes/services/calc/types.py',
      sha256: 'd6d124fbdb6b1ae74dc5689cb08345bab035c54eae43af14ebf047d97af1d222' },
    { name: 'recipes.services.calc.engine', path: 'recipes/services/calc/engine.py',
      sha256: 'd4352c6cdadc961dff417e6b189941c9aa02a4532880c85124a3aa14456afab0' },
  ] });
}
module.exports = { recipeOracle };
