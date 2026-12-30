// Volledige begrensde proefinvoer; scopevergelijking is geen productie-autorisatie.
(() => {
  const { D } = ProofDecimal;
  const rules = Object.freeze({ ...ProofMoney.sourceHashes, 'pricing/services.py': AccountDiscountProof.sourceHash });
  class MoneyInputError extends Error {
    constructor() { super('Geldinvoer is onvolledig, wijkt af of valt buiten het bewezen rekenbereik'); this.name = 'MoneyInputError'; }
  }
  const require = condition => { if (!condition) throw new MoneyInputError(); };
  const object = value => value !== null && typeof value === 'object'
    && [Object.prototype, null].includes(Object.getPrototypeOf(value));
  const shape = (value, keys) => object(value) && Object.keys(value).length === keys.length
    && keys.every(key => Object.hasOwn(value, key));
  function decimal(value) { require(typeof value === 'string'); D(value); }
  function array(value, size = null) {
    require(Array.isArray(value) && value.length <= 64 && (size === null || value.length === size)
      && Object.keys(value).length === value.length);
    // Eigen indices apart controleren: een extra property kan een ontbrekende index maskeren.
    for (let index = 0; index < value.length; index++) require(Object.hasOwn(value, index));
  }
  function vector(value, size = null) { array(value, size); value.forEach(decimal); }
  function sameScope(actual, expected) {
    const keys = ['tenant', 'actor', 'workspace'];
    require(shape(actual, keys) && shape(expected, keys));
    for (const key of keys) require(typeof expected[key] === 'string'
      && /^[a-z0-9-]{1,80}$/.test(expected[key]) && actual[key] === expected[key]);
  }
  const validators = Object.freeze({
    display: input => vector(input, 1),
    excl_to_incl: input => vector(input, 2),
    round_trip: input => vector(input, 2),
    derived: input => vector(input, 2),
    vat: input => {
      require(shape(input, ['lines', 'incl']) && typeof input.incl === 'boolean');
      array(input.lines); input.lines.forEach(line => vector(line, 2));
    },
    allocate: input => {
      require(shape(input, ['total', 'weights'])); decimal(input.total); vector(input.weights);
    },
    cash: input => {
      require(object(input) && Object.keys(input).length <= 64);
      for (const [denomination, count] of Object.entries(input)) {
        require(/^[+-]?\d{1,128}$/.test(denomination) && Number.isSafeInteger(count));
      }
    },
    account_discount: () => {}, // De private kortingkern valideert zijn exacte nullable schema.
  });
  function calculate(supplied, suppliedScope) {
    try {
      const [input, expected] = structuredClone([supplied, suppliedScope]);
      require(shape(input, ['schema', 'scope', 'rules', 'currency', 'complete', 'op', 'payload']));
      sameScope(input.scope, expected);
      require(input.schema === 'money-input-proof-v1' && input.currency === 'EUR' && input.complete === true);
      require(shape(input.rules, Object.keys(rules)) && Object.entries(rules).every(([key, value]) => input.rules[key] === value));
      require(typeof input.op === 'string' && Object.hasOwn(validators, input.op));
      validators[input.op](input.payload);
      const result = input.op === 'account_discount' ? AccountDiscountProof.calculate(input.payload)
        : ProofMoney.calculate({ op: input.op, input: input.payload });
      return { rules: { ...rules }, currency: 'EUR', result };
    } catch { throw new MoneyInputError(); }
  }
  globalThis.MoneyProof = Object.freeze({ calculate, MoneyInputError });
})();
