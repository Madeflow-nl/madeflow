// Uitsluitend de vaste lokale PG-bulkproef; de framed export wordt volledig gecontroleerd vóór gebruik.
const { spawn } = require('node:child_process');
const { mkdtempSync, readFileSync, realpathSync } = require('node:fs');
const { join, resolve, sep } = require('node:path');
const { createHash, createPublicKey, verify } = require('node:crypto');
const { sourceSnapshot } = require('./pg-oracle');
const ROOT = realpathSync(resolve(__dirname, '../..'));
const BULK = 'tests/offline_proof/test_bulk_work.py', SIZE = 10000, ROWS = 60000;
const MAGIC = Buffer.from('offline-bulk-work-v1\n'), PREFIX = 'command-json-ascii-v1\n';
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const must = condition => { if (!condition) throw new Error('Ongeldige bulkwerkexport'); };
const shape = (value, keys) => value && !Array.isArray(value) && typeof value === 'object'
  && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
const sorted = value => JSON.stringify(Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : 1)));
const u32 = n => { const b = Buffer.alloc(4); b.writeUInt32BE(n); return b; };

function sources() {
  const absolute = realpathSync(resolve(ROOT, BULK)); must(absolute.startsWith(ROOT + sep));
  return { ...sourceSnapshot(), [BULK]: hash(readFileSync(absolute)) };
}
// Spiegel van command_for; de exportbytes moeten exact deze canonieke vorm hebben.
function commandFor(tenant, ordinal, phase) {
  const serial = ((tenant - 1) * SIZE + ordinal) * 3 + phase + 1;
  return { schema: 'command-proof-v1', tenant, actor: tenant === 1 ? 'writer_a' : 'writer_b',
    workspace: tenant === 1 ? 'workspace-a' : 'workspace-b', generation: 1, epoch: 1,
    operation: '00000009-0000-4000-8000-' + String(serial).padStart(12, '0'),
    object_id: (tenant - 1) * SIZE + ordinal + 1, base_revision: phase, value: [12, 15, 18][phase], effect: true };
}
function parseEvidence(text) {
  must(text.length <= 8192); const value = JSON.parse(text);
  must(shape(value, ['ackTrust', 'allOriginalBytesPreserved', 'counts', 'deliveredHash', 'exportBytes', 'exportHash',
    'exportedWorkBytes', 'inputHash', 'nativeBrowser', 'originalCommands', 'originalsHash', 'pending', 'signatures', 'signedReceipts']));
  must(sorted(value.counts) === sorted({ admission_ticket: 2, bulk_input: 60000, command_audit: 40000, command_intent: 40000,
    command_receipt: 40000, journal: 60000, parent: 20000, signed_ack: 40000 }));
  must(value.allOriginalBytesPreserved === true && value.exportedWorkBytes === true && value.nativeBrowser === false
    && value.pending === 20000 && value.originalCommands === ROWS && value.signedReceipts === 40000 && value.signatures === 40000);
  must(['deliveredHash', 'exportHash', 'inputHash', 'originalsHash'].every(k => /^[a-f0-9]{64}$/.test(value[k] ?? '')));
  must(Number.isSafeInteger(value.exportBytes) && value.exportBytes > 0 && value.exportBytes <= 256 * 1024 * 1024);
  const t = value.ackTrust;
  must(shape(t, ['issuer', 'kid', 'spki']) && t.issuer === 'offline-proof-ack-issuer' && t.kid === 'ack-key-1' && /^[a-f0-9]{182}$/.test(t.spki));
  return value;
}
function parseBulkOutput(output, before, after) {
  must(output.code === 0 && output.signal === null && !output.overflow && !output.error && sorted(before) === sorted(after));
  const lines = (output.stderr + '\n' + output.stdout).replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '').replace(/\r/g, '').split('\n');
  const expected = { ...before, 'tests/__init__.py': hash('') }; // Containerinitializer is bewust leeg.
  const logged = lines.map(line => /^(requirements\.lock|tests\/[\w/]+\.py) ([a-f0-9]{64})$/.exec(line)).filter(Boolean);
  must(logged.length === Object.keys(expected).length && logged.every(([, path, digest]) => expected[path] === digest));
  must(new Set(logged.map(m => m[1])).size === logged.length);
  const proof = lines.map(line => /^proof-1\s+\| ?(.*)$/.exec(line)?.[1]).filter(line => line !== undefined);
  const one = expression => { const m = proof.map(line => expression.exec(line)).filter(Boolean); must(m.length === 1); return m[0]; };
  one(/^Ran 1 test in [\d.]+s$/); one(/^OK$/);
  return parseEvidence(one(/^BULK WORK EVIDENCE (.+)$/)[1]);
}
// Volledige controle: bytes, volgorde, canonieke opdrachten, beide serverhashes en iedere ES256-handtekening.
function readBulkExport(bytes, evidence) {
  must(Buffer.isBuffer(bytes) && bytes.length === evidence.exportBytes && hash(bytes) === evidence.exportHash);
  must(bytes.subarray(0, MAGIC.length).equals(MAGIC));
  const end = bytes.indexOf(10, MAGIC.length); must(end > 0);
  const trustText = bytes.subarray(MAGIC.length, end).toString('latin1'), trust = JSON.parse(trustText);
  must(trustText === sorted(evidence.ackTrust) && sorted(trust) === trustText);
  const key = createPublicKey({ key: Buffer.from(trust.spki, 'hex'), format: 'der', type: 'spki' });
  const inputs = createHash('sha256'), delivered = createHash('sha256'), rows = [];
  let offset = end + 1;
  const take = n => { must(offset + n <= bytes.length); const part = bytes.subarray(offset, offset + n); offset += n; return part; };
  for (let n = 0; n < ROWS; n++) {
    const tenant = 1 + Math.floor(n / 30000), ordinal = Math.floor(n / 3) % SIZE, phase = n % 3, head = take(2);
    must(head[0] === tenant && head[1] === phase);
    const command = commandFor(tenant, ordinal, phase), original = take(take(4).readUInt32BE()), ack = take(take(4).readUInt32BE());
    must(original.toString('latin1') === PREFIX + sorted(command));
    inputs.update(Buffer.concat([u32(original.length), original]));
    if (phase === 2) { must(ack.length === 0); rows.push({ tenant, phase, original, ack: null }); continue; }
    must(ack.length > 0 && ack.length <= 8192); delivered.update(Buffer.concat([u32(ack.length), ack]));
    const envelope = JSON.parse(ack.toString('latin1'));
    must(shape(envelope, ['alg', 'kid', 'payload', 'signature']) && sorted(envelope) === ack.toString('latin1'));
    must(envelope.alg === 'ES256' && envelope.kid === trust.kid && /^[a-f0-9]{128}$/.test(envelope.signature));
    must(verify('sha256', Buffer.from(envelope.payload), { key, dsaEncoding: 'ieee-p1363' }, Buffer.from(envelope.signature, 'hex')));
    const payload = JSON.parse(envelope.payload);
    must(payload.code === 'accepted' && payload.kind === 'ack' && payload.request_hash === hash(original)
      && ['tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation'].every(k => payload[k] === command[k])
      && sorted(payload.result) === sorted({ object_id: command.object_id, revision: phase + 1, value: command.value }));
    rows.push({ tenant, phase, original, ack });
  }
  must(offset === bytes.length && inputs.digest('hex') === evidence.inputHash && delivered.digest('hex') === evidence.deliveredHash);
  return { trust, rows };
}
async function runBulkExport() {
  if (['DOCKER_HOST', 'DOCKER_CONTEXT', 'BUILDX_BUILDER'].some(key => process.env[key])) throw new Error('Verwijder Docker-bestemmingsoverrides');
  const before = sources(), target = join(mkdtempSync('/private/tmp/offline-bulk-export-'), 'bulk-work.bin');
  const env = Object.fromEntries(['PATH', 'HOME', 'TMPDIR'].filter(key => process.env[key]).map(key => [key, process.env[key]]));
  env.PYTHONDONTWRITEBYTECODE = '1'; env.PYTHONUNBUFFERED = '1';
  const output = await new Promise(done => {
    const child = spawn('python3', ['-m', 'tests.offline_proof.journal_fixture', '--bulk-work', '--export', target],
      { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] });
    const result = { stdout: '', stderr: '', overflow: false, error: false }; let size = 0;
    for (const stream of ['stdout', 'stderr']) {
      child[stream].setEncoding('utf8');
      child[stream].on('data', chunk => { size += Buffer.byteLength(chunk); if (size > 4 * 1024 * 1024) result.overflow = true; else result[stream] += chunk; });
      child[stream].on('error', () => { result.error = true; });
    }
    child.on('error', () => { result.error = true; });
    child.on('close', (code, signal) => done({ ...result, code, signal }));
  });
  const evidence = parseBulkOutput(output, before, sources()), bytes = readFileSync(target);
  const { trust, rows } = readBulkExport(bytes, evidence);
  console.info('BULK WORK EXPORT ' + JSON.stringify({ target, sources: before, evidence }));
  return { target, bytes, trust, rows, evidence, sources: before };
}
module.exports = { runBulkExport, readBulkExport, parseBulkOutput, parseEvidence, commandFor, sources, MAGIC };
