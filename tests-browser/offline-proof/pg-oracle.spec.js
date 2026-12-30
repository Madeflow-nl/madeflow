const { test, expect } = require('@playwright/test');
const { createHash, createPublicKey, verify } = require('node:crypto');
const { readSignedServer, parseServerOutput, sourceSnapshot } = require('./pg-oracle');
const publicMarker = value => JSON.stringify(value).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029');
let proof;
test.beforeAll(async () => { test.setTimeout(1_800_000); proof = await readSignedServer(); });

test('bridge levert daadwerkelijk opgeslagen Python/PG-bytes met onafhankelijke signature/hashcontrole', () => {
  const { fixture: { command, envelope, trust }, evidence } = proof;
  const payload = JSON.parse(envelope.payload);
  const preimage = 'command-json-ascii-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(command).sort()));
  expect(payload.request_hash).toBe(createHash('sha256').update(preimage).digest('hex'));
  expect(payload.result).toEqual({ object_id: 1, revision: 1, value: 12 });
  expect(payload.kind).toBe('ack'); expect(evidence.tests).toBeGreaterThanOrEqual(88);
  expect(verify('sha256', Buffer.from(envelope.payload), {
    key: createPublicKey({ key: Buffer.from(trust.spki, 'hex'), format: 'der', type: 'spki' }),
    dsaEncoding: 'ieee-p1363',
  }, Buffer.from(envelope.signature, 'hex'))).toBe(true);
  expect(evidence.sources).toEqual(sourceSnapshot());
  expect(Object.keys(proof.fixture).sort()).toEqual(['command', 'cryptography', 'envelope', 'trust']);
});

test('parser weigert mislukte of onvolledige runner en afwijkende bronidentiteit', () => {
  // Parsercontracttest met synthetisch transcript; bovenstaande test doet de echte run.
  const sources = sourceSnapshot(), empty = createHash('sha256').update('').digest('hex');
  const hashes = Object.entries({ ...sources, 'tests/__init__.py': empty }).map(([p, h]) => `${p} ${h}`).join('\n');
  const fixtureLine = 'proof-1  | C14B_PUBLIC_FIXTURE ' + JSON.stringify(proof.fixture);
  const admissionLine = 'proof-1  | C14C_PUBLIC_FIXTURE ' + JSON.stringify(proof.admission);
  const entityLine = 'proof-1  | C14D_PUBLIC_FIXTURE ' + publicMarker(proof.entity);
  const chainLine = 'proof-1  | C15D_PUBLIC_FIXTURE ' + publicMarker(proof.chain);
  const output = { code: 0, signal: null, overflow: false, stdout: [
    'proof-1  | Runtime 3.12.16 aarch64 {\'cryptography\': \'50.0.1\'}',
    'proof-1  | PostgreSQL 160015 database offline_proof_0123456789ab',
    fixtureLine, admissionLine, entityLine, chainLine, 'proof-1  | Ran 88 tests in 3.2s', 'proof-1  | OK',
  ].join('\n'), stderr: hashes };
  expect(parseServerOutput(output, sources, sources).fixture).toEqual(proof.fixture);
  expect(parseServerOutput(output, sources, sources).admission).toEqual(proof.admission);
  const bad = [ { code: 1 }, { code: null }, { signal: 'SIGTERM' }, { overflow: true },
    { stdout: output.stdout + '\n' + fixtureLine },
    { stdout: output.stdout.replace(fixtureLine, fixtureLine.replace('proof-1', 'db-1')) },
    { stdout: output.stdout.replace('50.0.1', '49.0.0') },
    { stdout: output.stdout.replace('160015', '160014') },
    { stdout: output.stdout.replace('Ran 88 tests', 'Ran 87 tests') },
    { stdout: output.stdout.replace('| OK', '| OK (skipped=1)') },
    { stderr: hashes.replace(sources['requirements.lock'], 'a'.repeat(64)) },
    { stderr: hashes.replace('tests/__init__.py ' + empty, 'tests/__init__.py ' + sources['tests/__init__.py']) },
    { stderr: hashes + '\n' + hashes.split('\n')[0] },
    { stdout: output.stdout.replace('C14B_PUBLIC_FIXTURE {', 'C14B_PUBLIC_FIXTURE {"privateKey":"forbidden",') },
  ];
  const malformedAdmission = [
    { ...proof.admission, privateKey: 'forbidden' }, { ...proof.admission, cryptography: '49.0.0' },
    { ...proof.admission, trust: { ...proof.admission.trust, issuer: 'offline-proof-ack-issuer' } },
    { ...proof.admission, trust: { ...proof.admission.trust, privateKey: 'forbidden' } },
    { ...proof.admission, trust: { ...proof.admission.trust, spki: '00' } },
    { ...proof.admission, context: { ...proof.admission.context, tenant: 0 } },
    { ...proof.admission, context: { ...proof.admission.context, actor: 'other' } },
    { ...proof.admission, context: { ...proof.admission.context, extra: 1 } },
    { ...proof.admission, now: -1 }, { ...proof.admission, now: 1.5 },
    { ...proof.admission, tickets: [] }, { ...proof.admission, tickets: ['00', '0'] },
    { ...proof.admission, tickets: ['00'.repeat(4097), proof.admission.tickets[1]] },
    { ...proof.admission, commands: [] },
    { ...proof.admission, commands: proof.admission.commands.map(c => ({ ...c, tenant: 2 })) },
    { ...proof.admission, commands: proof.admission.commands.map(c => ({ ...c, schema: 'entity-command-proof-v1' })) },
    { ...proof.admission, commands: proof.admission.commands.map(c => ({ ...c, extra: true })) },
    { ...proof.admission, commands: proof.admission.commands.map(c => ({ ...c, value: true })) },
    { ...proof.admission, commands: proof.admission.commands.map(c => ({ ...c, operation: 'bad' })) },
  ];
  for (const value of malformedAdmission) bad.push({ stdout: output.stdout.replace(admissionLine,
    'proof-1  | C14C_PUBLIC_FIXTURE ' + JSON.stringify(value)) });
  bad.push({ stdout: output.stdout.replace(admissionLine, '') },
    { stdout: output.stdout + '\n' + admissionLine },
    { stdout: output.stdout.replace(admissionLine, admissionLine.replace('proof-1', 'db-1')) },
    { stdout: output.stdout.replace(admissionLine, 'proof-1  | C14C_PUBLIC_FIXTURE ' + ' '.repeat(32769)) });
  expect(parseServerOutput(output, sources, sources).entity).toEqual(proof.entity);
  const altered = change => { const value = structuredClone(proof.entity); change(value); return value; };
  const malformedEntity = [
    altered(v => { v.privateKey = 'forbidden'; }), altered(v => { delete v.ticket; }),
    altered(v => { v.cryptography = 'other'; }), altered(v => { v.now = -1; }),
    ...['trust', 'admission_trust'].flatMap(key => [
      altered(v => { v[key].privateKey = 'forbidden'; }), altered(v => { v[key].issuer = 'other'; }),
      altered(v => { v[key].kid = 'other'; }), altered(v => { v[key].spki += '\n'; }),
    ]),
    altered(v => { [v.trust, v.admission_trust] = [v.admission_trust, v.trust]; }),
    ...['', '0', 'gg', 'AA', '00'.repeat(4097), '00\n'].flatMap(hex => [
      altered(v => { v.ticket = hex; }), altered(v => { v.command_hex[0] = hex; }),
      altered(v => { v.envelopes[1] = hex; }), altered(v => { v.byte_vectors[0].command_hex = hex; }),
    ]),
    ...['commands', 'command_hex', 'envelopes', 'byte_vectors'].map(key => altered(v => { v[key].pop(); })),
    altered(v => { v.context.extra = 1; }), altered(v => { v.context.workspace += '\n'; }),
    ...[true, 1.5, '1', 0].map(value => altered(v => { v.context.generation = value; })),
    ...['schema', 'kind', 'actor', 'workspace'].map(key => altered(v => { v.commands[0][key] = 'other'; })),
    ...['tenant', 'generation', 'epoch'].map(key => altered(v => { v.commands[0][key] += 1; })),
    altered(v => { v.commands[0].extra = 1; }), altered(v => { delete v.commands[0].name; }),
    altered(v => { v.commands[1].name = 'extra'; }), altered(v => { v.commands[1].value = true; }),
    altered(v => { v.commands[0].operation += '\n'; }), altered(v => { v.commands.reverse(); }),
    altered(v => { v.commands[1].operation = v.commands[0].operation; }),
    altered(v => { v.commands[1].predecessor = v.commands[0].client_uuid; }),
    altered(v => { v.commands[1].customer_client = v.commands[0].operation; }),
    ...['', '🥐'.repeat(81), '\0', '\ud800'].map(name => altered(v => { v.commands[0].name = name; })),
    ...['é@x.invalid', 'a'.repeat(255), 'a@b.invalid\0'].map(email => altered(v => { v.commands[0].email = email; })),
    altered(v => { v.byte_vectors[0].extra = 1; }), altered(v => { v.byte_vectors[1].id = v.byte_vectors[0].id; }),
  ];
  for (const value of malformedEntity) bad.push({ stdout: output.stdout.replace(entityLine,
    'proof-1  | C14D_PUBLIC_FIXTURE ' + publicMarker(value)) });
  bad.push({ stdout: output.stdout.replace(entityLine, '') }, { stdout: output.stdout + '\n' + entityLine },
    { stdout: output.stdout.replace(entityLine, entityLine.replace('proof-1', 'db-1')) },
    { stdout: output.stdout.replace(entityLine, 'proof-1  | C14D_PUBLIC_FIXTURE ' + ' '.repeat(65537)) });
  expect(parseServerOutput(output, sources, sources).chain).toEqual(proof.chain);
  const changedChain = change => { const value = structuredClone(proof.chain); change(value); return value; };
  const invalidChains = [
    ...['admission_trust', 'ticket', 'now'].map(k => changedChain(v => { delete v[k]; })),
    ...[true, -1, 1.5, '1', null, Number.MAX_SAFE_INTEGER].map(now => changedChain(v => { v.now = now; })),
    changedChain(v => { v.admission_trust.privateKey = 'forbidden'; }), changedChain(v => { v.admission_trust.issuer = 'other'; }),
    changedChain(v => { v.admission_trust.kid = 'other'; }), changedChain(v => { v.admission_trust.spki = '00'; }),
    ...['0', 'gg', 'AA', '00'.repeat(4097), '00\n', Buffer.from('{}').toString('hex')].map(ticket => changedChain(v => { v.ticket = ticket; })),
    changedChain(v => { v.privateKey = 'forbidden'; }), changedChain(v => { delete v.context; }),
    changedChain(v => { v.trust.privateKey = 'forbidden'; }), changedChain(v => { v.trust.issuer = 'other'; }),
    changedChain(v => { v.cryptography = 'other'; }), changedChain(v => { v.context.extra = 1; }),
    changedChain(v => { v.context.tenant = 0; }), changedChain(v => { v.context.workspace += '\n'; }),
    ...['commands', 'command_hex', 'envelopes'].map(k => changedChain(v => { v[k].pop(); })),
    ...['schema', 'actor', 'workspace'].map(k => changedChain(v => { v.commands[1][k] = 'other'; })),
    ...['tenant', 'generation', 'epoch', 'base_revision', 'object_id', 'value'].map(k => changedChain(v => { v.commands[1][k] += 1; })),
    changedChain(v => { v.commands[1].effect = false; }), changedChain(v => { v.commands[0].value = true; }),
    changedChain(v => { v.commands[1].operation = v.commands[0].operation; }), changedChain(v => { v.commands[0].operation += '\n'; }),
    changedChain(v => { v.commands[0].extra = 1; }), changedChain(v => { v.commands.reverse(); }),
    ...['0', 'gg', 'AA', '00'.repeat(4097), '00\n'].flatMap(hex => [
      changedChain(v => { v.command_hex[0] = hex; }), changedChain(v => { v.envelopes[1] = hex; }),
    ]),
    changedChain(v => { v.envelopes[0] = Buffer.from('{}').toString('hex'); }),
  ];
  for (const value of invalidChains) bad.push({ stdout: output.stdout.replace(chainLine, 'proof-1  | C15D_PUBLIC_FIXTURE ' + publicMarker(value)) });
  bad.push({ stdout: output.stdout.replace(chainLine, '') }, { stdout: output.stdout + '\n' + chainLine },
    { stdout: output.stdout.replace(chainLine, chainLine.replace('proof-1', 'db-1')) },
    { stdout: output.stdout.replace(chainLine, 'proof-1  | C15D_PUBLIC_FIXTURE ' + ' '.repeat(32769)) });
  for (const change of bad) expect(() => parseServerOutput({ ...output, ...change }, sources, sources)).toThrow();
  expect(() => parseServerOutput(output, sources, { ...sources, 'requirements.lock': 'b'.repeat(64) })).toThrow();
});

test('admissionbrug levert twee werkelijk geregistreerde oorspronkelijke epochs met echte Python-signatures', () => {
  const { admission: { context, now, trust, tickets, commands } } = proof;
  const key = createPublicKey({ key: Buffer.from(trust.spki, 'hex'), format: 'der', type: 'spki' });
  const payloads = tickets.map((hex, index) => {
    const ticket = JSON.parse(Buffer.from(hex, 'hex').toString('utf8'));
    expect(verify('sha256', Buffer.from(ticket.payload), { key, dsaEncoding: 'ieee-p1363' },
      Buffer.from(ticket.signature, 'hex'))).toBe(true);
    const payload = JSON.parse(ticket.payload);
    expect(payload).toMatchObject({ ...context, kind: 'admission', schema: 'admission-proof-v1',
      command_schema: 'command-proof-v1', epoch: commands[index].epoch, issuer: trust.issuer, kid: trust.kid });
    expect(payload.expires_at - payload.issued_at).toBe(30 * 86400000);
    expect(payload.issued_at).toBeLessThanOrEqual(now); expect(now).toBeLessThan(payload.expires_at);
    expect(commands[index]).toMatchObject(context); return payload;
  });
  expect(payloads[0].epoch).toBe(1); expect(payloads[1].epoch).toBe(2);
  expect(payloads[1].issued_at - payloads[0].issued_at).toBe(86400000);
  expect(proof.evidence.sources).toEqual(sourceSnapshot());
});

test('entitybrug behoudt echte klant/orderbytes, bigintstrings en geregistreerd entityticket', () => {
  const { entity: e } = proof;
  const decode = (hex, trust) => {
    const envelope = JSON.parse(Buffer.from(hex, 'hex').toString('utf8'));
    const key = createPublicKey({ key: Buffer.from(trust.spki, 'hex'), format: 'der', type: 'spki' });
    expect(verify('sha256', Buffer.from(envelope.payload), { key, dsaEncoding: 'ieee-p1363' },
      Buffer.from(envelope.signature, 'hex'))).toBe(true);
    return JSON.parse(envelope.payload);
  };
  const canonical = command => Buffer.from('entity-json-utf8-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(command).sort())));
  const receipt = (index, ackHex, commandHex) => {
    const command = e.commands[index], payload = decode(ackHex, e.trust);
    expect(Buffer.from(commandHex, 'hex')).toEqual(canonical(command));
    expect(payload).toMatchObject({ ...e.context, epoch: command.epoch, operation: command.operation,
      protocol_version: 1, schema: 'entity-mapping-receipt-proof-v1', hash_profile: 'entity-json-utf8-v1', kind: 'ack', algorithm: 'ES256', code: 'accepted',
      issuer: e.trust.issuer, kid: e.trust.kid, audience: 'backoffice-offline',
      request_hash: createHash('sha256').update(Buffer.from(commandHex, 'hex')).digest('hex') });
    expect(Object.keys(payload).sort()).toEqual(['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch',
      'operation', 'hash_profile', 'request_hash', 'code', 'result', 'protocol_version', 'kind', 'issuer', 'kid', 'algorithm', 'audience'].sort());
    expect(Object.keys(payload.result).sort()).toEqual(['client_uuid', 'kind', 'server_id', 'server_uuid']);
    expect(payload.result).toMatchObject({ client_uuid: command.client_uuid, kind: command.kind,
      server_id: index === 0 ? '9007199254740993' : '9223372036854775807' });
    expect(payload.result.server_uuid).toHaveLength(36);
    expect(payload.result.server_uuid).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  };
  e.commands.forEach((_, index) => receipt(index, e.envelopes[index], e.command_hex[index]));
  expect(() => receipt(0, e.envelopes[1], e.command_hex[0])).toThrow();
  expect(() => receipt(0, e.envelopes[0], e.command_hex[1])).toThrow();
  const ticket = decode(e.ticket, e.admission_trust);
  expect(Object.keys(ticket).sort()).toEqual(['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch',
    'protocol_version', 'kind', 'issuer', 'kid', 'algorithm', 'audience', 'command_schema', 'issued_at', 'expires_at'].sort());
  expect(ticket).toMatchObject({ ...e.context, schema: 'admission-proof-v1', kind: 'admission', algorithm: 'ES256',
    audience: 'backoffice-offline', protocol_version: 1, command_schema: 'entity-command-proof-v1',
    issuer: e.admission_trust.issuer, kid: e.admission_trust.kid, epoch: e.commands[0].epoch });
  expect(ticket.issued_at).toBe(e.now); expect(ticket.expires_at - ticket.issued_at).toBe(30 * 86400000);
  for (const vector of e.byte_vectors) expect(Buffer.from(vector.command_hex, 'hex')).toEqual(canonical(vector.command));
  expect(e.byte_vectors[0].command.name).toBe('🥐'.repeat(80));
  expect(e.byte_vectors[2].command_hex).not.toBe(e.byte_vectors[3].command_hex);
});

function checkChain(value) {
  const { commands, command_hex, envelopes, trust, context, admission_trust, ticket, now } = value;
  const admission = JSON.parse(Buffer.from(ticket, 'hex').toString('utf8'));
  const admissionKey = createPublicKey({ key: Buffer.from(admission_trust.spki, 'hex'), format: 'der', type: 'spki' });
  expect(verify('sha256', Buffer.from(admission.payload), { key: admissionKey, dsaEncoding: 'ieee-p1363' }, Buffer.from(admission.signature, 'hex'))).toBe(true);
  expect(JSON.parse(admission.payload)).toEqual({ schema: 'admission-proof-v1', protocol_version: 1, ...context,
    epoch: commands[0].epoch, command_schema: commands[0].schema, kind: 'admission', issuer: admission_trust.issuer,
    kid: admission_trust.kid, algorithm: 'ES256', audience: 'backoffice-offline', issued_at: now, expires_at: now + 30 * 86400000 });
  const key = createPublicKey({ key: Buffer.from(trust.spki, 'hex'), format: 'der', type: 'spki' });
  for (let index = 0; index < 2; index++) {
    const command = commands[index], bytes = Buffer.from(command_hex[index], 'hex');
    const canonical = 'command-json-ascii-v1\n' + JSON.stringify(Object.fromEntries(Object.entries(command).sort()));
    expect(bytes.equals(Buffer.from(canonical))).toBe(true);
    const envelope = JSON.parse(Buffer.from(envelopes[index], 'hex').toString('utf8'));
    expect(verify('sha256', Buffer.from(envelope.payload), { key, dsaEncoding: 'ieee-p1363' }, Buffer.from(envelope.signature, 'hex'))).toBe(true);
    expect(JSON.parse(envelope.payload)).toEqual({ schema: 'command-receipt-proof-v1', ...context, epoch: command.epoch,
      operation: command.operation, hash_profile: 'command-json-ascii-v1', request_hash: createHash('sha256').update(bytes).digest('hex'),
      code: 'accepted', result: { object_id: 1, revision: index + 1, value: index ? 15 : 12 }, protocol_version: 1,
      kind: 'ack', issuer: trust.issuer, kid: trust.kid, algorithm: 'ES256', audience: 'backoffice-offline' });
  }
}
test('opvolgerbrug bindt echte A/B-acceptaties aan oorspronkelijke bytes en dezelfde epoch', () => {
  checkChain(proof.chain);
  for (const field of ['command_hex', 'envelopes']) {
    const changed = structuredClone(proof.chain); changed[field].reverse(); expect(() => checkChain(changed)).toThrow();
  }
  expect(Object.keys(proof.chain).sort()).toEqual(['admission_trust', 'command_hex', 'commands', 'context', 'cryptography', 'envelopes', 'now', 'ticket', 'trust']);
  const foreign = structuredClone(proof.chain); foreign.ticket = proof.admission.tickets[0]; expect(() => checkChain(foreign)).toThrow();
  foreign.admission_trust = proof.admission.trust; foreign.ticket = proof.admission.tickets[1];
  foreign.now = JSON.parse(JSON.parse(Buffer.from(foreign.ticket, 'hex').toString('utf8')).payload).issued_at;
  expect(() => checkChain(foreign)).toThrow();
  expect(proof.chain.commands.map(c => c.epoch)).toEqual([1, 1]);
  expect(proof.evidence.sources).toEqual(sourceSnapshot());
});
