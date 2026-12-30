// Alleen expliciete selectie: echte PG-bulkproef (ca. 2 min) plus volledige Node-controle van de export.
const { test, expect } = require('@playwright/test');
const { createHash, createPublicKey, verify } = require('node:crypto');
const { runBulkExport, readBulkExport, parseEvidence, commandFor, MAGIC } = require('./bulk-work-export');
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
let proof;
test.beforeAll(async ({}, info) => {
  if (info.project.name !== 'chromium') return; // Node/PG-proef eenmaal; geen browser nodig.
  test.setTimeout(1_800_000); proof = await runBulkExport();
});

test('alle 60.000 oorspronkelijke opdrachten en 40.000 ACK-bytes verlaten PG exact', ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'Node/PG-exportproef eenmaal');
  const { rows, evidence, bytes } = proof;
  expect(rows).toHaveLength(60000); expect(bytes.length).toBe(evidence.exportBytes);
  expect(rows.filter(r => r.ack === null).map(r => r.phase)).toEqual(Array(20000).fill(2));
  expect(new Set(rows.map(r => r.original.toString())).size).toBe(60000);
  // Onafhankelijke steekproef naast de volledige controle in de reader.
  const key = createPublicKey({ key: Buffer.from(proof.trust.spki, 'hex'), format: 'der', type: 'spki' });
  for (const index of [0, 1, 29998, 30000, 59997, 59998]) {
    const { ack, original } = rows[index], envelope = JSON.parse(ack);
    expect(verify('sha256', Buffer.from(envelope.payload), { key, dsaEncoding: 'ieee-p1363' }, Buffer.from(envelope.signature, 'hex'))).toBe(true);
    expect(JSON.parse(envelope.payload).request_hash).toBe(hash(original));
  }
});

test('export weigert iedere afwijking, ook met een bijgewerkte bestandshash', ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'Node/PG-exportproef eenmaal');
  const { bytes, evidence } = proof, start = bytes.indexOf(10, MAGIC.length) + 1;
  const frame = n => { // Offset van frame n binnen de originele export.
    let at = start; for (let i = 0; i < n; i++) { at += 2; at += 4 + bytes.readUInt32BE(at); at += 4 + bytes.readUInt32BE(at); } return at;
  };
  const rehashed = mutated => [mutated, { ...evidence, exportBytes: mutated.length, exportHash: hash(mutated) }];
  const flip = at => { const m = Buffer.from(bytes); m[at] ^= 1; return m; };
  const first = frame(0), second = frame(1), third = frame(2), ackStart = first + 6 + bytes.readUInt32BE(first + 2) + 4;
  const cases = {
    bestandshash: [flip(first + 10), evidence],
    origineel: rehashed(flip(first + 10)),
    ackHandtekening: rehashed(flip(ackStart + bytes.readUInt32BE(ackStart - 4) - 4)),
    fase: rehashed(flip(first + 1)),
    volgorde: rehashed(Buffer.concat([bytes.subarray(0, first), bytes.subarray(second, third), bytes.subarray(first, second), bytes.subarray(third)])),
    afgekapt: rehashed(bytes.subarray(0, bytes.length - 1)),
    naloop: rehashed(Buffer.concat([bytes, Buffer.from([0])])),
    pendingMetAck: rehashed(Buffer.concat([bytes.subarray(0, frame(3) - 4), Buffer.from([0, 0, 0, 1, 0x7b]), bytes.subarray(frame(3))])),
    trust: [bytes, { ...evidence, ackTrust: { ...evidence.ackTrust, spki: evidence.ackTrust.spki.replace(/.$/, c => c === '0' ? '1' : '0') } }],
  };
  for (const [name, [mutated, changed]] of Object.entries(cases)) {
    expect(() => readBulkExport(mutated, changed), name).toThrow('Ongeldige bulkwerkexport');
  }
  expect(() => parseEvidence(JSON.stringify({ ...evidence, exportedWorkBytes: false }))).toThrow('Ongeldige bulkwerkexport');
  expect(() => parseEvidence(JSON.stringify({ ...evidence, signatures: 39999 }))).toThrow('Ongeldige bulkwerkexport');
  expect(commandFor(2, 9999, 2).operation).toBe('00000009-0000-4000-8000-000000060000');
});
