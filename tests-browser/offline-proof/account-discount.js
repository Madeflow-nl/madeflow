// Private proef van de pure accountkorting; geen prijsresolutie of tenantautorisatie.
(() => {
  const { D, HALF_EVEN } = ProofDecimal, zero = D('0'), one = D('1'), hundred = D('100');
  const sourceHash = 'a72c2223870ecc9263f3b9b4ad57277361b5b6c89a9affc75f8e3d93f12a9866';
  class DiscountInputError extends Error {
    constructor() { super('Ongeldige kortingsinvoer'); this.name = 'DiscountInputError'; }
  }
  const require = condition => { if (!condition) throw new DiscountInputError(); };
  const shape = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const value = input => { require(input === null || typeof input === 'string'); return input === null ? null : D(input); };
  function calculate(suppliedInput) {
    const input = structuredClone(suppliedInput); require(shape(input, ['amount', 'account']));
    require(input.account === null || shape(input.account, ['discount_percentage']));
    const amount = value(input.amount), discount = input.account === null ? null : value(input.account.discount_percentage);
    // De bron kwantiseert bij nul/ontbrekend percentage niet, bij een negatieve clamp wel.
    if (amount === null || discount === null || discount.cmp(zero) === 0) return { value: amount?.toString() ?? null };
    const percentage = discount.cmp(zero) < 0 ? zero : discount.cmp(hundred) > 0 ? hundred : discount;
    return { value: amount.mul(one.sub(percentage.div(hundred))).quantize(2, HALF_EVEN).toString() };
  }
  globalThis.AccountDiscountProof = Object.freeze({ calculate, sourceHash });
})();
