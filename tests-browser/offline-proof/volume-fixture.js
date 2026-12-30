// Deterministische synthetische opslagprojecties; geen uitgevoerde productiewriters.
(() => {
const MIB = 1024 * 1024;
const CONFIG = Object.freeze({ S: [12, 24, 8, 40, 4, 17, 64, 128],
  M: [10000, 2000, 500, 100000, 1000, 1024, 10000, 20000],
  L: [100000, 10000, 2000, 1000000, 10000, 8192, 50000, 100000] });
const id = (kind, index = 0) => `${kind}-${String(index).padStart(8, '0')}`;
const dayIndex = (index, count) => Math.floor(index * (count >= 3653 ? 3653 / count : 3652 / (count - 1)));

function spec(name) {
  if (!Object.hasOwn(CONFIG, name)) throw new Error('Ongeldige volumefixture');
  const [customers, products, recipes, orders, schedules, documentCount, pending, acks] = CONFIG[name];
  return Object.freeze({ version: 'offline-volume-v1', seed: 20261104, phase: 'planned', name,
    reference: '2026-11-04T12:00:00Z', zone: 'Europe/Amsterdam',
    customers, products, recipes, orders, schedules, documentCount, pending, acks,
    coreRows: customers + products + recipes + 6 * orders + schedules,
    baseRows: customers + 3 * products + 2 * recipes + 7 * orders + 3 * schedules + 32,
    documentBytes: (name === 'S' ? 9 : name === 'M' ? 1024 : 8447) * MIB,
    documentChunks: name === 'S' ? 24 : name === 'M' ? 1024 : 8447 });
}

function binding(name, tenant, generation) {
  const plan = spec(name);
  if (!['tenant-a', 'tenant-b'].includes(tenant) || ![1, 2].includes(generation)) throw new Error('Ongeldige volumefixture');
  return plan;
}

function* documents(name, tenant, generation) {
  const { createHash } = require('node:crypto'); // Alleen de Node-documentgenerator gebruikt crypto.
  const plan = binding(name, tenant, generation);
  for (let index = 0; index < plan.documentCount; index++) {
    const seed = createHash('sha256').update(`offline-volume-v1:20261104:${tenant}:${generation}:${index}`).digest().readUInt32BE();
    const bytes = name === 'S' ? (index < 16 ? 65536 : 8 * MIB)
      : name === 'L' && index === 8191 ? 256 * MIB : MIB;
    yield { id: id('document', index), bytes, mime: 'image/png', seed,
      owner: index < 2 ? id('invoice') : id('product', index % plan.products),
      source: index === 1 ? id('document') : null };
  }
}

function* support(row) {
  yield row('tenant', 0, [], { name: 'Synthetische bakkerij' });
  for (const [index, role] of ['owner', 'baker', 'employee', 'cashier', 'employee'].entries()) {
    yield row('staff', index, [id('tenant')], { role, active: index !== 4 });
  }
  yield row('ingredient', 0, [], { name: 'Proefbloem', unit: 'g' });
  yield row('price-category', 0, [], { name: 'Proefprijs' });
  yield row('account', 0, [id('customer')], { consent: true });
  yield row('address', 0, [id('customer')], { city: 'Proefstad' });
  yield row('invoice-policy', 0, [id('tenant')], { automaticEffects: 'blocked' });
  yield row('invoice', 0, [id('order'), id('invoice-policy')], { total: '12.50', documentRefs: [id('document')] });
  yield row('invoice-line', 0, [id('invoice'), ...[0, 1, 2, 3, 4].map(n => id('order-line', n))], { total: '12.50' });
  yield row('payment', 0, [id('order', 1)], { amount: '12.50', method: 'cash' });
  yield row('refund', 0, [id('payment')], { amount: '1.00' });
  yield row('cash-count', 0, [id('payment'), id('refund'), id('staff')], { amount: '11.50' });
  yield row('return', 0, [id('order', 1), id('refund')], { quantity: 1 });
  yield row('daily-revenue', 0, [id('order', 1)], { amount: '12.50' });
  yield row('supplier', 0, [], { name: 'Proefleverancier' });
  yield row('delivery', 0, [id('supplier')], { received: true });
  yield row('delivery-line', 0, [id('delivery'), id('ingredient')], { grams: '1000.00' });
  yield row('origin-fact', 0, [id('supplier'), id('ingredient')], { country: 'NL' });
  yield row('mass-balance-archive', 0, [id('origin-fact')], { documentRefs: [id('document', 3)] });
  yield row('stock-correction', 0, [id('product')], { quantity: '1.00' });
  yield row('showcase', 0, [id('product')], { imported: true, documentRefs: [id('document', 2)] });
  yield row('settings', 0, [id('tenant')], { mailEnabled: false });
  yield row('outbound-message', 0, [id('invoice'), id('customer')], { state: 'blocked', documentRefs: [id('document')] });
  yield row('delivery-event', 0, [id('outbound-message')], { state: 'prepared' });
  yield row('forecast', 0, [id('product')], { expected: '42.00' });
  yield row('alert', 0, [id('forecast')], { state: 'open' });
  yield row('tombstone', 0, [], { deletedIdentity: 'removed-product-00000000' });
  yield row('maintenance-audit', 0, [id('tombstone'), id('staff')], { action: 'fixture-delete' });
}

function* rows(name, tenant, generation) {
  const p = binding(name, tenant, generation);
  const row = (kind, index, refs = [], fields = {}) => ({ id: id(kind, index),
    data: { kind, tenant, revision: generation, refs, ...fields } });
  for (let i = 0; i < p.customers; i++) yield row('customer', i, [id('staff')], { name: `${tenant} klant ${i}` });
  for (let i = 0; i < p.products; i++) yield row('product', i, [], { name: `${tenant} product ${i}`, unit: 'piece' });
  for (let i = 0; i < p.recipes; i++) yield row('recipe', i, [], { name: `${tenant} recept ${i}`, weight: '100.00' });
  for (let i = 0; i < p.orders; i++) yield row('order', i, [id('customer', i % p.customers)], {
    occurred_at: new Date(Date.UTC(2016, 10, 4, 12) + dayIndex(i, p.orders) * 86400000).toISOString(), total: '12.50' });
  for (let i = 0; i < 5 * p.orders; i++) yield row('order-line', i,
    [id('order', Math.floor(i / 5)), id('product', i % p.products)], { quantity: 1, unitPrice: '2.50' });
  for (let i = 0; i < p.schedules; i++) yield row('schedule', i, [id('customer', i % p.customers)], { weekday: i % 7 });
  for (let i = 0; i < p.products; i++) {
    yield row('product-price', i, [id('product', i), id('price-category')], { price: '2.50' });
    yield row('product-recipe', i, [id('product', i), id('recipe', i % p.recipes)]);
  }
  for (let i = 0; i < p.recipes; i++) yield row('recipe-line', i, [id('recipe', i), id('ingredient')], { percentage: '100.00' });
  for (let i = 0; i < p.schedules; i++) {
    yield row('schedule-line', i, [id('schedule', i), id('product', i % p.products)], { quantity: 1 });
    yield row('schedule-order', i, [id('schedule', i), id('order', i)]);
  }
  for (let i = 0; i < p.orders; i++) yield row('order-status-log', i, [id('order', i), id('staff')], { status: 'confirmed' });
  yield* support(row);
}
if (typeof module === 'object' && module.exports) module.exports = { spec, rows, documents, dayIndex, id };
else globalThis.VolumeFixture = Object.freeze({ spec, rows });
})();
