const { test, expect } = require('./harness');
const { spec, rows, documents, dayIndex } = require('./volume-fixture');

test('vaste S/M/L-aantallen blijven exact, inclusief kinderen, documenten, pending en ACK', () => {
  const expected = {
    S: [288, 424, 17, 24, 9437184, 64, 128],
    M: [613500, 720032, 1024, 1024, 1073741824, 10000, 20000],
    L: [6122000, 7164032, 8192, 8447, 8857321472, 50000, 100000],
  };
  for (const [name, values] of Object.entries(expected)) {
    const plan = spec(name);
    expect([plan.coreRows, plan.baseRows, plan.documentCount, plan.documentChunks,
      plan.documentBytes, plan.pending, plan.acks]).toEqual(values);
    const docs = [...documents(name, 'tenant-a', 1)];
    expect(docs).toHaveLength(plan.documentCount);
    expect(docs.reduce((sum, doc) => sum + doc.bytes, 0)).toBe(plan.documentBytes);
    expect(docs.reduce((sum, doc) => sum + Math.ceil(doc.bytes / 1048576), 0)).toBe(plan.documentChunks);
    expect(docs.every(doc => !('hash' in doc) && !('verified' in doc))).toBe(true);
    expect(plan.phase).toBe('planned');
  }
  expect(spec('L').documentBytes * 4).toBe(35429285888);
});

test('S bevat een volledige gekoppelde proefgraaf met twee tenants en vervangende basis', () => {
  const records = [...rows('S', 'tenant-a', 1)];
  const documentsA = [...documents('S', 'tenant-a', 1)];
  const ids = new Set(records.map(row => row.id)), docs = new Set(documentsA.map(doc => doc.id));
  expect(records).toHaveLength(424);
  expect(ids.size).toBe(424);
  for (const row of records) {
    expect(row.data.tenant).toBe('tenant-a');
    for (const ref of row.data.refs) expect(ids.has(ref), `${row.id} -> ${ref}`).toBe(true);
    for (const ref of row.data.documentRefs || []) expect(docs.has(ref), `${row.id} -> ${ref}`).toBe(true);
  }
  for (const doc of documentsA) {
    expect(ids.has(doc.owner)).toBe(true);
    if (doc.source) expect(docs.has(doc.source)).toBe(true);
  }
  const ofKind = kind => records.filter(row => row.data.kind === kind);
  expect(ofKind('staff').map(row => [row.data.role, row.data.active])).toEqual([
    ['owner', true], ['baker', true], ['employee', true], ['cashier', true], ['employee', false],
  ]);
  for (const order of ofKind('order')) {
    expect(ofKind('order-line').filter(line => line.data.refs.includes(order.id))).toHaveLength(5);
  }
  expect(ofKind('order').map(row => row.data.occurred_at).at(0)).toBe('2016-11-04T12:00:00.000Z');
  expect(ofKind('order').map(row => row.data.occurred_at).at(-1)).toBe('2026-11-04T12:00:00.000Z');
  expect([...rows('S', 'tenant-b', 1)].map(row => row.id)).toEqual(records.map(row => row.id));
  expect([...rows('S', 'tenant-b', 1)].every(row => row.data.tenant === 'tenant-b')).toBe(true);
  expect([...rows('S', 'tenant-a', 2)].every(row => row.data.revision === 2)).toBe(true);
  expect([...rows('S', 'tenant-a', 1)]).toEqual(records);
  expect([...documents('S', 'tenant-a', 2)].map(doc => doc.seed)).not.toEqual(documentsA.map(doc => doc.seed));
});

test('historie bestrijkt 3653 dagen zonder afsnijden en ongeldige fixtures worden geweigerd', () => {
  for (const name of ['M', 'L']) {
    const count = spec(name).orders, histogram = new Array(3653).fill(0);
    for (let index = 0; index < count; index++) histogram[dayIndex(index, count)]++;
    expect(histogram.reduce((a, b) => a + b, 0)).toBe(count);
    expect(new Set(histogram)).toEqual(new Set(name === 'M' ? [27, 28] : [273, 274]));
    expect(histogram.filter(n => n === (name === 'M' ? 28 : 274))).toHaveLength(name === 'M' ? 1369 : 2731);
  }
  expect(() => spec('XS')).toThrow('Ongeldige volumefixture');
  expect(() => [...rows('S', 'real-tenant', 1)]).toThrow('Ongeldige volumefixture');
  expect(() => [...documents('S', 'tenant-a', 3)]).toThrow('Ongeldige volumefixture');
});
