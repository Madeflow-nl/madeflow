// Uitsluitend Node-testfixture: overdrachtsticket, atomaire consumptie en voltooiing, duurzaam op schijf.
const { generateKeyPairSync, sign, verify, createPublicKey, randomUUID } = require('node:crypto');
const fs = require('node:fs');
const { join } = require('node:path');
const TTL = 600000, UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const TICKET = ['kind', 'ticket_id', 'tenant', 'actor', 'source_origin', 'source_workspace', 'target_origin',
  'target_installation', 'manifest_sha256', 'generation', 'issued_at', 'expires_at'];
class TransferError extends Error { constructor(code) { super('Overdracht geweigerd: ' + code); this.name = 'TransferError'; this.code = code; } }
const must = (condition, code) => { if (!condition) throw new TransferError(code); };
const shape = (v, keys) => v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === keys.length && keys.every(k => Object.hasOwn(v, k));
const sorted = v => JSON.stringify(Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])));
const id = v => typeof v === 'string' && /^[a-z0-9-]{1,80}$/.test(v);
const origin = v => typeof v === 'string' && /^http:\/\/(127\.0\.0\.1|localhost):[1-9][0-9]{0,4}$/.test(v);

// Eén bestand per registratie: tijdelijk schrijven, fsync, dan link() als atomaire eenmaligheid.
function once(directory, name, bytes, hook) {
  const target = join(directory, name), temp = join(directory, '.' + name + '.' + randomUUID());
  const fd = fs.openSync(temp, fs.constants.O_CREAT | fs.constants.O_EXCL | fs.constants.O_WRONLY, 0o600);
  try { fs.writeSync(fd, bytes); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  try {
    hook('before-link');
    try { fs.linkSync(temp, target); } catch (e) { if (e.code !== 'EEXIST') throw e; return false; }
    const dir = fs.openSync(directory, 'r'); try { fs.fsyncSync(dir); } finally { fs.closeSync(dir); }
    return true;
  } finally { fs.rmSync(temp, { force: true }); }
}
function read(directory, name) {
  try { return fs.readFileSync(join(directory, name)); } catch (e) { if (e.code === 'ENOENT') return null; throw e; }
}

function open(directory, keys, hook = () => {}) {
  const info = fs.lstatSync(directory);
  must(info.isDirectory() && (info.mode & 0o077) === 0 && info.uid === process.getuid(), 'registry');
  const { privateKey, publicKey } = keys, trust = Object.freeze({ issuer: 'offline-proof-transfer', kid: 'transfer-key-1',
    spki: publicKey.export({ type: 'spki', format: 'der' }).toString('hex') });
  const signed = value => Buffer.from(sorted({ alg: 'ES256', kid: trust.kid, payload: sorted(value),
    signature: sign('sha256', Buffer.from(sorted(value)), { key: privateKey, dsaEncoding: 'ieee-p1363' }).toString('hex') }));
  // Eigen tickets worden opnieuw geverifieerd; een payload zonder geldige handtekening opent niets.
  function ticket(raw) {
    let envelope, value;
    try { envelope = JSON.parse(raw); value = JSON.parse(envelope.payload); } catch { must(false, 'ticket'); }
    must(shape(envelope, ['alg', 'kid', 'payload', 'signature']) && sorted(envelope) === String(raw) && envelope.kid === trust.kid
      && /^[a-f0-9]{128}$/.test(envelope.signature) && verify('sha256', Buffer.from(envelope.payload),
        { key: publicKey, dsaEncoding: 'ieee-p1363' }, Buffer.from(envelope.signature, 'hex')), 'signature');
    must(shape(value, TICKET) && sorted(value) === envelope.payload && value.kind === 'transfer-ticket', 'ticket');
    return value;
  }
  return Object.freeze({ trust,
    issue(context, now) {
      const c = structuredClone(context);
      must(shape(c, TICKET.slice(2, 10)) && id(c.tenant) && id(c.actor) && id(c.source_workspace) && id(c.target_installation)
        && origin(c.source_origin) && origin(c.target_origin) && c.source_origin !== c.target_origin
        && /^[a-f0-9]{64}$/.test(c.manifest_sha256) && Number.isSafeInteger(c.generation) && c.generation > 0
        && Number.isSafeInteger(now) && now >= 0, 'context');
      return signed({ kind: 'transfer-ticket', ticket_id: randomUUID(), ...c, issued_at: now, expires_at: now + TTL });
    },
    // Zelfde ticket+installatie+import+manifest geeft exact dezelfde opgeslagen bevestiging, ook na expiry.
    consume(raw, request, now) {
      const t = ticket(raw), r = structuredClone(request);
      must(shape(r, ['target_installation', 'target_origin', 'import_id', 'manifest_sha256']) && UUID.test(r.import_id ?? ''), 'request');
      must(r.target_installation === t.target_installation && r.target_origin === t.target_origin
        && r.manifest_sha256 === t.manifest_sha256, 'binding');
      const name = t.ticket_id + '.consumed', binding = sorted({ ticket_id: t.ticket_id, ...r });
      const existing = () => { const b = read(directory, name); if (!b) return null; const s = JSON.parse(b);
        must(s.binding === binding, 'consumed'); return Buffer.from(s.confirmation); };
      const known = existing(); if (known) return known;
      must(Number.isSafeInteger(now) && now >= t.issued_at && now < t.expires_at, 'expired');
      const confirmation = signed({ kind: 'transfer-consumed', ticket_id: t.ticket_id, tenant: t.tenant, actor: t.actor,
        source_origin: t.source_origin, generation: t.generation, ...r, consumed_at: now });
      once(directory, name, Buffer.from(JSON.stringify({ binding, confirmation: confirmation.toString() })), hook);
      return existing();
    },
    // Voltooiing alleen na geregistreerde consumptie met dezelfde import; idempotent en duurzaam.
    complete(raw, importId) {
      const t = ticket(raw), stored = read(directory, t.ticket_id + '.consumed');
      must(stored && JSON.parse(JSON.parse(stored).binding).import_id === importId, 'not-consumed');
      const name = t.ticket_id + '.completed', done = read(directory, name); if (done) return done;
      once(directory, name, signed({ kind: 'transfer-completed', ticket_id: t.ticket_id, import_id: importId,
        target_installation: t.target_installation, manifest_sha256: t.manifest_sha256 }), hook);
      return read(directory, name);
    },
    status(raw) { const t = ticket(raw); return { consumed: Boolean(read(directory, t.ticket_id + '.consumed')), completed: read(directory, t.ticket_id + '.completed') }; },
  });
}
const keys = () => generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
const exportKeys = k => ({ privateKey: k.privateKey.export({ type: 'pkcs8', format: 'pem' }), publicKey: k.publicKey.export({ type: 'spki', format: 'pem' }) });
const importKeys = k => ({ privateKey: require('node:crypto').createPrivateKey(k.privateKey), publicKey: createPublicKey(k.publicKey) });
module.exports = { open, keys, exportKeys, importKeys, TransferError, TTL };
