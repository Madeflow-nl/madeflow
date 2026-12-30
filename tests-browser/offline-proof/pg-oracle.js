// Uitsluitend het vaste lokale PostgreSQL-harnas; nooit een fixture uit een eerdere log.
const { spawn } = require('node:child_process');
const { readFileSync, realpathSync } = require('node:fs');
const { resolve, sep } = require('node:path');
const { createHash } = require('node:crypto');
const ROOT = realpathSync(resolve(__dirname, '../..'));
const FILES = ['requirements.lock', 'tests/__init__.py', ...['__init__', 'journal_fixture', 'test_journal',
  'publication_fixture', 'test_publication', 'replica_fixture', 'test_replica', 'command_fixture',
  'test_command_receipts', 'signed_receipt_fixture', 'admission_fixture', 'test_signed_receipts', 'identity_fixture', 'test_identity',
  'entity_acceptance_fixture', 'test_entity_receipts', 'test_entity_concurrency', 'test_entity_evidence'].map(n => `tests/offline_proof/${n}.py`)];
const hash = bytes => createHash('sha256').update(bytes).digest('hex');
const must = condition => { if (!condition) throw new Error('Ongeldig signed-serverbewijs'); };
const shape = (value, keys) => value && !Array.isArray(value) && typeof value === 'object'
  && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
function sourceSnapshot() {
  return Object.fromEntries(FILES.map(path => {
    const absolute = realpathSync(resolve(ROOT, path)); must(absolute.startsWith(ROOT + sep));
    const bytes = readFileSync(absolute); must(bytes.length <= 2 * 1024 * 1024);
    return [path, hash(bytes)];
  }));
}
function parseAdmission(encoded) {
  must(encoded.length <= 32768); const value = JSON.parse(encoded);
  must(shape(value, ['cryptography', 'trust', 'context', 'now', 'tickets', 'commands']) && value.cryptography === '50.0.1');
  const { trust, context, now, tickets, commands } = value;
  const integer = (number, low = 0) => Number.isSafeInteger(number) && number >= low && number <= 999999999;
  must(shape(trust, ['issuer', 'kid', 'spki']) && trust.issuer === 'offline-proof-admission-issuer' && trust.kid === 'admission-key-1'
    && typeof trust.spki === 'string' && /^[a-f0-9]{182}$/.test(trust.spki));
  must(shape(context, ['tenant', 'actor', 'workspace', 'generation']) && integer(context.tenant, 1) && integer(context.generation, 1)
    && ['writer_a', 'writer_b'].includes(context.actor) && typeof context.workspace === 'string' && /^[a-z0-9-]{1,80}$/.test(context.workspace));
  must(Number.isSafeInteger(now) && now >= 0);
  must(Array.isArray(tickets) && tickets.length === 2 && tickets[0] !== tickets[1]
    && tickets.every(ticket => typeof ticket === 'string' && ticket.length <= 8192 && /^(?:[a-f0-9]{2})+$/.test(ticket)));
  const fields = ['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation', 'object_id', 'base_revision', 'value', 'effect'];
  must(Array.isArray(commands) && commands.length === 2 && commands.every(command => shape(command, fields)
    && command.schema === 'command-proof-v1' && Object.keys(context).every(key => command[key] === context[key])
    && integer(command.epoch, 1) && integer(command.object_id, 1) && integer(command.base_revision) && integer(command.value)
    && typeof command.effect === 'boolean' && typeof command.operation === 'string'
    && /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(command.operation)));
  must(commands[0].epoch < commands[1].epoch && commands[0].operation !== commands[1].operation);
  return value; // Openbare bytes, nog geen native browserverificatie of toegangsclaim.
}
const full = (pattern, value) => typeof value === 'string' && pattern.exec(value)?.[0] === value;
const uuid = value => full(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/, value);
const hexBytes = value => full(/^(?:[a-f0-9]{2})+$/, value) && value.length <= 8192;
function publicTrust(trust, family) {
  must(shape(trust, ['issuer', 'kid', 'spki']) && trust.issuer === `offline-proof-${family}-issuer`
    && trust.kid === `${family}-key-1` && full(/^[a-f0-9]{182}$/, trust.spki));
}
function entityCommand(command, context) {
  must(command && ['customer', 'order'].includes(command.kind));
  const extra = command.kind === 'customer' ? ['name', 'email'] : ['customer_client', 'predecessor', 'value'];
  must(shape(command, ['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation', 'kind', 'client_uuid', ...extra]));
  const integer = (n, low = 0) => Number.isSafeInteger(n) && n >= low && n <= 999999999;
  must(command.schema === 'entity-command-proof-v1' && Object.keys(context).every(key => command[key] === context[key])
    && integer(command.epoch, 1) && uuid(command.operation) && uuid(command.client_uuid));
  if (command.kind === 'customer') {
    must(typeof command.name === 'string' && [...command.name].length >= 1 && [...command.name].length <= 80
      && !command.name.includes('\0') && Buffer.from(command.name).toString('utf8') === command.name);
    must(typeof command.email === 'string' && command.email.length <= 254 && full(/^[\x01-\x7f]*$/, command.email));
    const mail = command.email.replace(/^[\x09-\x0d\x1c-\x20]+|[\x09-\x0d\x1c-\x20]+$/g, '');
    must(mail === '' || full(/^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/, mail));
  } else must(uuid(command.customer_client) && uuid(command.predecessor)
    && command.predecessor !== command.operation && integer(command.value));
}
function rawEnvelope(hex, kid) {
  must(hexBytes(hex)); const bytes = Buffer.from(hex, 'hex'), text = bytes.toString('utf8');
  must(Buffer.from(text).equals(bytes)); const envelope = JSON.parse(text);
  must(shape(envelope, ['alg', 'kid', 'payload', 'signature']) && envelope.alg === 'ES256' && envelope.kid === kid
    && typeof envelope.payload === 'string' && Buffer.byteLength(envelope.payload) >= 1
    && Buffer.byteLength(envelope.payload) <= 4096 && full(/^[a-f0-9]{128}$/, envelope.signature));
}
function parseEntity(encoded) {
  must(Buffer.byteLength(encoded) <= 65536); const value = JSON.parse(encoded);
  must(shape(value, ['cryptography', 'trust', 'context', 'now', 'admission_trust', 'ticket',
    'commands', 'command_hex', 'envelopes', 'byte_vectors']) && value.cryptography === '50.0.1');
  const { trust, context, now, admission_trust, commands, command_hex, envelopes, byte_vectors } = value;
  publicTrust(trust, 'ack'); publicTrust(admission_trust, 'admission');
  const positive = n => Number.isSafeInteger(n) && n >= 1 && n <= 999999999;
  must(shape(context, ['tenant', 'actor', 'workspace', 'generation']) && positive(context.tenant) && positive(context.generation)
    && ['writer_a', 'writer_b'].includes(context.actor) && full(/^[a-z0-9-]{1,80}$/, context.workspace));
  must(Number.isSafeInteger(now) && now >= 0); rawEnvelope(value.ticket, admission_trust.kid);
  must(Array.isArray(commands) && commands.length === 2); commands.forEach(command => entityCommand(command, context));
  must(commands[0].kind === 'customer' && commands[1].kind === 'order' && commands[0].epoch === commands[1].epoch
    && commands[0].operation !== commands[1].operation && commands[1].predecessor === commands[0].operation
    && commands[1].customer_client === commands[0].client_uuid);
  must(Array.isArray(command_hex) && command_hex.length === 2 && command_hex.every(hexBytes));
  must(Array.isArray(envelopes) && envelopes.length === 2); envelopes.forEach(hex => rawEnvelope(hex, trust.kid));
  const ids = ['emoji80', 'controls', 'nfd', 'nfc', 'order-zero', 'order-max'];
  must(Array.isArray(byte_vectors) && byte_vectors.length === ids.length);
  byte_vectors.forEach((vector, index) => {
    must(shape(vector, ['id', 'command', 'command_hex']) && vector.id === ids[index] && hexBytes(vector.command_hex));
    entityCommand(vector.command, context);
  });
  return value; // Transport/DTO-contract; handtekeningcontrole gebeurt onafhankelijk in de spec.
}
function parseChain(encoded) {
  must(Buffer.byteLength(encoded) <= 32768); const value = JSON.parse(encoded);
  must(shape(value, ['cryptography', 'trust', 'context', 'commands', 'command_hex', 'envelopes', 'admission_trust', 'ticket', 'now']) && value.cryptography === '50.0.1');
  const { trust, context, commands, command_hex, envelopes, admission_trust, ticket, now } = value; publicTrust(trust, 'ack');
  publicTrust(admission_trust, 'admission'); rawEnvelope(ticket, admission_trust.kid);
  must(Number.isSafeInteger(now) && now >= 0 && now <= Number.MAX_SAFE_INTEGER - 30 * 86400000);
  const integer = (n, low = 0) => Number.isSafeInteger(n) && n >= low && n <= 999999999;
  must(shape(context, ['tenant', 'actor', 'workspace', 'generation']) && integer(context.tenant, 1) && integer(context.generation, 1)
    && ['writer_a', 'writer_b'].includes(context.actor) && full(/^[a-z0-9-]{1,80}$/, context.workspace));
  const fields = ['schema', ...Object.keys(context), 'epoch', 'operation', 'object_id', 'base_revision', 'value', 'effect'];
  must(Array.isArray(commands) && commands.length === 2 && commands.every(command => shape(command, fields)
    && command.schema === 'command-proof-v1' && Object.keys(context).every(key => command[key] === context[key])
    && integer(command.epoch, 1) && integer(command.object_id, 1) && integer(command.base_revision) && integer(command.value)
    && uuid(command.operation) && typeof command.effect === 'boolean'));
  must(commands[0].operation !== commands[1].operation
    && ['epoch', 'object_id', 'effect'].every(key => commands[0][key] === commands[1][key])
    && commands[0].base_revision === 0 && commands[0].value === 12 && commands[1].base_revision === 1 && commands[1].value === 15);
  must(Array.isArray(command_hex) && command_hex.length === 2 && command_hex.every(hexBytes));
  must(Array.isArray(envelopes) && envelopes.length === 2); envelopes.forEach(hex => rawEnvelope(hex, trust.kid));
  return value; // Authentieke acceptatie en native ACK-verwerking blijven afzonderlijk bewijs.
}
function parseServerOutput(output, before, after) {
  must(output.code === 0 && output.signal === null && !output.overflow && !output.error);
  must(JSON.stringify(before) === JSON.stringify(after));
  const lines = (output.stderr + '\n' + output.stdout).replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, '').replace(/\r/g, '').split('\n');
  const expected = { ...before, 'tests/__init__.py': hash('') }; // Containerinitializer is bewust leeg.
  const logged = lines.map(line => /^(requirements\.lock|tests\/[\w/]+\.py) ([a-f0-9]{64})$/.exec(line)).filter(Boolean);
  must(logged.length === FILES.length && new Set(logged.map(m => m[1])).size === FILES.length);
  must(logged.every(([, path, digest]) => expected[path] === digest));
  const proof = lines.map(line => /^proof-1\s+\| ?(.*)$/.exec(line)?.[1]).filter(line => line !== undefined);
  const one = expression => { const matches = proof.map(line => expression.exec(line)).filter(Boolean); must(matches.length === 1); return matches[0]; };
  const runtime = one(/^Runtime 3\.12\.16 (?:aarch64|x86_64) .*'cryptography': '50\.0\.1'.*$/)[0];
  const databases = proof.map(line => /PostgreSQL (\d+) database (offline_proof_[a-f0-9]{12})$/.exec(line)).filter(Boolean);
  must(databases.length > 0 && databases.every(m => m[1] === '160015' && m[2] === databases[0][2]));
  const count = Number(one(/^Ran (\d+) tests in [\d.]+s$/)[1]); must(count >= 88); one(/^OK$/);
  const encoded = one(/^C14B_PUBLIC_FIXTURE (.+)$/)[1]; must(encoded.length <= 16384);
  const fixture = JSON.parse(encoded);
  must(shape(fixture, ['cryptography', 'trust', 'command', 'envelope']) && fixture.cryptography === '50.0.1');
  const { trust, envelope, command } = fixture;
  must(shape(trust, ['issuer', 'kid', 'spki']) && trust.issuer === 'offline-proof-ack-issuer' && trust.kid === 'ack-key-1'
    && typeof trust.spki === 'string' && /^[a-f0-9]{182}$/.test(trust.spki));
  must(shape(envelope, ['alg', 'kid', 'payload', 'signature']) && envelope.alg === 'ES256' && envelope.kid === trust.kid
    && typeof envelope.payload === 'string' && Buffer.byteLength(envelope.payload) <= 4096
    && typeof envelope.signature === 'string' && /^[a-f0-9]{128}$/.test(envelope.signature));
  must(shape(command, ['schema', 'tenant', 'actor', 'workspace', 'generation', 'epoch', 'operation', 'object_id', 'base_revision', 'value', 'effect'])
    && command.schema === 'command-proof-v1');
  const admission = parseAdmission(one(/^C14C_PUBLIC_FIXTURE (.+)$/)[1]);
  const entity = parseEntity(one(/^C14D_PUBLIC_FIXTURE (.+)$/)[1]);
  const chain = parseChain(one(/^C15D_PUBLIC_FIXTURE (.+)$/)[1]);
  return { fixture, admission, entity, chain, evidence: { runtime, database: databases[0][2], tests: count, sources: before } };
}
async function readSignedServer() {
  if (['DOCKER_HOST', 'DOCKER_CONTEXT', 'BUILDX_BUILDER'].some(key => process.env[key])) throw new Error('Verwijder Docker-bestemmingsoverrides');
  const before = sourceSnapshot();
  const env = Object.fromEntries(['PATH', 'HOME', 'TMPDIR'].filter(key => process.env[key]).map(key => [key, process.env[key]]));
  env.PYTHONDONTWRITEBYTECODE = '1'; env.PYTHONUNBUFFERED = '1';
  const output = await new Promise(resolveOutput => {
    const child = spawn('python3', ['-m', 'tests.offline_proof.journal_fixture'], { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] });
    const result = { stdout: '', stderr: '', overflow: false, error: false }; let size = 0;
    for (const stream of ['stdout', 'stderr']) {
      child[stream].setEncoding('utf8');
      child[stream].on('data', chunk => {
        size += Buffer.byteLength(chunk);
        if (size > 4 * 1024 * 1024) result.overflow = true;
        else result[stream] += chunk;
      }); // Ook bij overflow blijven lezen: Python moet zijn eigen finally kunnen afmaken.
      child[stream].on('error', () => { result.error = true; });
    }
    child.on('error', () => { result.error = true; });
    child.on('close', (code, signal) => resolveOutput({ ...result, code, signal }));
  });
  const result = parseServerOutput(output, before, sourceSnapshot());
  console.info('SIGNED SERVER ORACLE', JSON.stringify(result.evidence));
  return result;
}
module.exports = { readSignedServer, parseServerOutput, sourceSnapshot };
