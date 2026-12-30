// Onveranderlijke synthetische feiten; geen boeking, betaalbewijs of serveracceptatie.
(() => {
  const { D } = ProofDecimal;
  class FactInputError extends Error {
    constructor() { super('Feit of beoordeling is ongeldig, ontbreekt of kan niet veilig worden opgeslagen'); this.name = 'FactInputError'; }
  }
  const require = condition => { if (!condition) throw new FactInputError(); };
  const shape = (value, keys) => value && typeof value === 'object' && Object.getPrototypeOf(value) === Object.prototype
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const id = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const uuid = value => typeof value === 'string' && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(value);
  const revision = (value, minimum) => Number.isSafeInteger(value) && value >= minimum;
  function cents(value, positive = false) {
    require(typeof value === 'string' && /^(0|[1-9]\d{0,17})\.\d{2}$/.test(value));
    require(D(value).cmp('0') >= (positive ? 1 : 0));
  }
  function instant(value) { TimeProof.calculate({ op: 'window', from: null, until: value, instants: [] }); }
  function binding(input, scope, amount) {
    MoneyProof.calculate({ schema: 'money-input-proof-v1', scope: input.scope, rules: input.rules,
      currency: input.currency, complete: true, op: 'account_discount', payload: { amount, account: null } }, scope);
  }
  function validFact(input, scope) {
    require(shape(input, ['schema', 'scope', 'rules', 'fact']) && input.schema === 'physical-fact-proof-v1');
    const fact = input.fact;
    require(shape(fact, ['id', 'kind', 'order_id', 'base_order_revision', 'base_payment_revision', 'agreed_total',
      'currency', 'occurred_at_us', 'clock_trust', 'cash', 'handed_over']) && uuid(fact.id) && id(fact.order_id));
    require(revision(fact.base_order_revision, 1) && revision(fact.base_payment_revision, 0));
    cents(fact.agreed_total); instant(fact.occurred_at_us);
    binding({ ...input, currency: fact.currency }, scope, fact.agreed_total);
    require(['trusted', 'unverified'].includes(fact.clock_trust));
    if (fact.kind === 'cash_received') {
      require(fact.handed_over === null && shape(fact.cash, ['amount', 'method']) && fact.cash.method === 'contant');
      cents(fact.cash.amount, true);
    } else {
      require(fact.kind === 'goods_handed_over' && fact.cash === null && Array.isArray(fact.handed_over)
        && fact.handed_over.length > 0 && fact.handed_over.length <= 64
        && Object.keys(fact.handed_over).length === fact.handed_over.length);
      const seen = new Set();
      for (const item of fact.handed_over) {
        require(shape(item, ['line_id', 'product_id', 'name', 'quantity']) && id(item.line_id) && id(item.product_id)
          && typeof item.name === 'string' && item.name.trim().length > 0 && item.name.length <= 256
          && Number.isSafeInteger(item.quantity) && item.quantity > 0 && !seen.has(item.line_id));
        seen.add(item.line_id);
      }
    }
    return fact;
  }
  function validObservation(value, scope, factId) {
    require(shape(value, ['schema', 'scope', 'rules', 'fact_id', 'order_id', 'received_at_us', 'current_order_revision',
      'current_payment_revision', 'current_total', 'current_outstanding', 'currency', 'period_state', 'outcome_known'])
      && value.schema === 'physical-review-proof-v1' && value.fact_id === factId && id(value.order_id));
    cents(value.current_total); cents(value.current_outstanding); instant(value.received_at_us);
    binding(value, scope, value.current_total);
    require(revision(value.current_order_revision, 1) && revision(value.current_payment_revision, 0)
      && ['open', 'closed', 'unknown'].includes(value.period_state) && typeof value.outcome_known === 'boolean');
  }
  function reconcile(fact, observation) {
    require(observation.order_id === fact.order_id);
    const reasons = [];
    if (fact.clock_trust === 'unverified') reasons.push('clock_unverified');
    if (BigInt(observation.received_at_us) < BigInt(fact.occurred_at_us)) reasons.push('clock_order');
    if (D(observation.current_total).cmp(fact.agreed_total) !== 0) reasons.push('price_changed');
    if (observation.current_order_revision !== fact.base_order_revision) reasons.push('order_changed');
    if (observation.current_payment_revision !== fact.base_payment_revision) reasons.push('payment_changed');
    if (observation.period_state !== 'open') reasons.push(`period_${observation.period_state}`);
    if (!observation.outcome_known) reasons.push('execution_unknown');
    if (fact.cash !== null && D(fact.cash.amount).cmp(observation.current_outstanding) !== 0) reasons.push('cash_outstanding_mismatch');
    return { state: reasons.length ? 'review_required' : 'awaiting_server_validation', reasons, fact, observation };
  }
  async function open(suppliedScope) {
    try {
      const scope = structuredClone(suppliedScope);
      binding({ scope, currency: 'EUR', rules: { ...ProofMoney.sourceHashes, 'pricing/services.py': AccountDiscountProof.sourceHash } }, scope, '0.00');
      const store = await ProofStore.open(scope); let closed = false;
      async function read(factId) {
        try {
          require(!closed && uuid(factId)); const row = await store.read(`fact-${factId}`); require(!closed);
          require(row && row.value && (row.localRevision === 1 || row.localRevision === 0));
          const fact = validFact(row.value, scope); require(fact.id === factId); return fact;
        } catch { throw new FactInputError(); }
      }
      return Object.freeze({
        read,
        async record(supplied, generation) {
          try {
            const input = structuredClone(supplied), fact = validFact(input, scope);
            require(!closed && id(generation)); const existing = await store.read(`fact-${fact.id}`);
            require(!closed && existing?.generation === generation && existing.base === null && existing.localRevision === 0);
            await store.edit(`fact-${fact.id}`, generation, 0, fact.id, input);
            return structuredClone(fact);
          } catch { throw new FactInputError(); }
        },
        async review(factId, supplied) {
          try {
            const observation = structuredClone(supplied); validObservation(observation, scope, factId);
            return reconcile(await read(factId), observation);
          } catch { throw new FactInputError(); }
        },
        close() { closed = true; store.close(); },
      });
    } catch { throw new FactInputError(); }
  }
  globalThis.PhysicalFactProof = Object.freeze({ open, FactInputError });
})();
