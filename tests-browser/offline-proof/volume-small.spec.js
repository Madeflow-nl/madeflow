const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test, expect, prepare } = require('./harness');
const { runVolume } = require('./volume-runner');
const assets = Object.fromEntries(['storage', 'capacity', 'volume-storage'].map(name =>
  [`/${name}.js`, readFileSync(join(__dirname, `${name}.js`), 'utf8')]));
test.use({ assets });

test('S bewaart twee tenants, twee volledige bases, alle documenten, pending en ACK-fixtures na koude start', async ({ harness: h }, info) => {
  test.setTimeout(120000);
  await runVolume(h, info, 'S');
});

test('een dubbele ACK-fixturesleutel rolt de hele batch terug en scopes blijven gescheiden', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(async () => {
    const a = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'volume-s' };
    const b = { ...a, tenant: 'tenant-b' };
    const rows = [0, 1].map(index => ({ operationId: `ack-${index}`, payloadHash: 'a'.repeat(64), outcome: 'fixture-accepted' }));
    await VolumeProof.putReceipts(a, [rows[0]]);
    let error;
    try { await VolumeProof.putReceipts(a, [rows[1], rows[0]]); } catch (failure) { error = failure.name; }
    await VolumeProof.putReceipts(b, [rows[1]]);
    let invalid;
    try { await VolumeProof.putReceipts({ ...a, tenant: '' }, rows); } catch (failure) { invalid = failure.message; }
    const invalidRows = [];
    for (const row of [null, { ...rows[0], operationId: ['ack-2'] },
      { ...rows[0], payloadHash: ['a'.repeat(64)] }, { ...rows[0], operationId: 123 }]) {
      try { await VolumeProof.putReceipts(a, [row]); invalidRows.push('accepted'); }
      catch (failure) { invalidRows.push(failure.message); }
    }
    return { error, invalid, invalidRows, a: await VolumeProof.receipts(a), b: await VolumeProof.receipts(b) };
  });
  expect(result.error).toBe('ConstraintError');
  expect(result.invalid).toBe('Ongeldige volumescope');
  expect(result.invalidRows).toEqual(new Array(4).fill('Ongeldige ACK-fixture'));
  expect(result.a).toHaveLength(1);
  expect(result.a[0].operationId).toBe('ack-0');
  expect(result.b).toHaveLength(1);
  expect(result.b[0].operationId).toBe('ack-1');
});
