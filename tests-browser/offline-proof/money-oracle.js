const { runOracle } = require('./oracle');
function moneyOracle() {
  return runOracle({ entry: 'tests/offline_proof/money_examples.py', schema: 'money-proof-v1', modules: [
    { name: 'pricing.utils', path: 'pricing/utils.py',
      sha256: '3e61454e2d68f147056e829e5103b951c2b3f6cc71eb33e7c6c128e67a3020bf' },
    { name: 'pricing.vat', path: 'pricing/vat.py',
      sha256: '882b878f6d6584cc4db878d27814488e4c8a4ba1093136a8c3330f68646817cf' },
    { name: 'kassa.services.kastelling_bedragen', path: 'kassa/services/kastelling_bedragen.py',
      sha256: '9f99a9c90da132ee489fc00648e54370337b08a295295e5ff15da217dfb5fcd0' },
  ] });
}
module.exports = { moneyOracle };
