// Private proefkern; complete domeininvoer en scopebinding volgen afzonderlijk.
(() => {
  const { D, HALF_UP } = ProofDecimal;
  const ZERO = D('0.00'), ONE = D('1'), HUNDRED = D('100');
  const sum = values => values.reduce((total, value) => total.add(value), ZERO);
  const cents = value => value.quantize(2, HALF_UP);
  const sourceHashes = Object.freeze({
    'pricing/utils.py': '3e61454e2d68f147056e829e5103b951c2b3f6cc71eb33e7c6c128e67a3020bf',
    'pricing/vat.py': '882b878f6d6584cc4db878d27814488e4c8a4ba1093136a8c3330f68646817cf',
    'kassa/services/kastelling_bedragen.py': '9f99a9c90da132ee489fc00648e54370337b08a295295e5ff15da217dfb5fcd0',
  });
  class ValueError extends Error {
    constructor() { super('Geen gewichten of nulgewichten bij een niet-nul totaal'); this.name = 'ValueError'; }
  }
  const exclToIncl = (amount, rate) => cents(amount.mul(ONE.add(rate)));
  const inclToExcl = (amount, rate) => amount.div(ONE.add(rate)).quantize(6, HALF_UP);
  const derived = (amount, discount) => amount.mul(ONE.sub(discount.div(HUNDRED))).quantize(6, HALF_UP);
  const inclusiveVat = (amount, rate) => cents(amount.mul(rate).div(ONE.add(rate)));
  const vatFromIncl = (amount, rate) => rate.cmp(ZERO) === 0 ? ZERO : inclusiveVat(amount, rate);

  function vatReport({ lines, incl }) {
    const decoded = lines.map(([amount, rate]) => [D(amount), D(rate)]), groups = new Map();
    for (const [amount, rate] of decoded) {
      const key = rate.toString(), current = groups.get(key);
      if (current) current.total = current.total.add(amount);
      else groups.set(key, { rate, total: ZERO.add(amount) });
    }
    const buckets = [...groups.values()].sort((left, right) => left.rate.cmp(right.rate))
      .map(({ rate, total }) => {
        const vat = incl ? inclusiveVat(total, rate) : cents(total.mul(rate));
        return { rate, base: incl ? total.sub(vat) : total, vat };
      });
    const totalExcl = sum(buckets.map(bucket => bucket.base)), totalVat = sum(buckets.map(bucket => bucket.vat));
    return {
      buckets: buckets.map(bucket => ({ rate: bucket.rate.toString(), base_excl: bucket.base.toString(), vat: bucket.vat.toFixed(2) })),
      totals: [totalExcl.toString(), totalVat.toFixed(2), totalExcl.add(totalVat).toString()],
      per_line_vat: incl ? decoded.map(([amount, rate]) => vatFromIncl(amount, rate).toFixed(2)) : null,
    };
  }
  function allocate({ total, weights }) {
    const amount = D(total), values = weights.map(D);
    if (!values.length) throw new ValueError();
    const weightSum = sum(values);
    if (weightSum.cmp(ZERO) === 0) {
      if (amount.cmp(ZERO) !== 0) throw new ValueError();
      return values.map(() => ZERO);
    }
    const parts = values.slice(0, -1).map(weight => cents(amount.mul(weight).div(weightSum)));
    parts.push(amount.sub(sum(parts))); return parts;
  }
  function cash(counts) {
    let centTotal = 0n;
    for (const [denomination, count] of Object.entries(counts)) {
      if (!/^[+-]?\d{1,128}$/.test(denomination) || !Number.isSafeInteger(count)) {
        throw new TypeError('Gehele coupure en veilige gehele telling vereist');
      }
      centTotal += BigInt(denomination) * BigInt(count);
    }
    return D(centTotal.toString()).div(HUNDRED).quantize(2); // Bron gebruikt hier HALF_EVEN.
  }
  const operations = {
    display: ([value]) => ({ value: cents(D(value)).toFixed(2) }),
    excl_to_incl: ([value, rate]) => ({ value: exclToIncl(D(value), D(rate)).toFixed(2) }),
    derived: ([value, discount]) => ({ value: derived(D(value), D(discount)).toFixed(6) }),
    round_trip: ([value, rate]) => {
      const tax = D(rate), stored = inclToExcl(D(value), tax);
      return { stored: stored.toFixed(6), display: exclToIncl(stored, tax).toFixed(2) };
    },
    vat: vatReport,
    allocate: input => ({ parts: allocate(input).map(value => value.toString()) }),
    cash: input => ({ value: cash(input).toFixed(2) }),
  };
  function calculate({ op, input }) {
    if (!Object.hasOwn(operations, op)) throw new TypeError('Onbekende geldbewerking');
    return operations[op](input);
  }
  globalThis.ProofMoney = Object.freeze({ calculate, sourceHashes });
})();
