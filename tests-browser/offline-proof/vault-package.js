// Begrensd herstelpakket in geheugen; geen duurzame import of toegangslease.
(() => {
  const VERSION = 'proof-package-v1', LIMIT = 1048576, MAX_RECORDS = 32, MAX_BYTES = 8 * LIMIT;
  const encoder = new TextEncoder(), decoder = new TextDecoder('utf-8', { fatal: true });
  class PackageError extends Error {
    constructor() { super('Herstelpakket geweigerd'); this.name = 'PackageError'; }
  }
  const fail = () => { throw new PackageError(); };
  const exact = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const clone = value => { try { return structuredClone(value); } catch { return fail(); } };
  const canonical = value => JSON.stringify(value, function(key, item) {
    return item && typeof item === 'object' && !Array.isArray(item)
      ? Object.fromEntries(Object.keys(item).sort().map(name => [name, item[name]])) : item;
  });
  const digest = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
    .map(byte => byte.toString(16).padStart(2, '0')).join('');
  const hashValue = value => digest(encoder.encode(canonical(value)));
  const identifier = value => typeof value === 'string' && /^[a-z0-9-]{1,80}$/.test(value);
  const hash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
  const positive = value => Number.isSafeInteger(value) && value > 0;
  const manifestMeta = binding => ({ kind: 'manifest', id: 'package-manifest', revision: 1, index: 0, total: 1, binding });
  function metadata(meta) {
    if (!exact(meta, ['kind', 'id', 'revision', 'index', 'total', 'binding']) || !identifier(meta.id)
      || !['operation', 'blob'].includes(meta.kind) || !positive(meta.revision) || meta.binding !== null
      || !Number.isSafeInteger(meta.index) || !positive(meta.total) || meta.total > MAX_RECORDS
      || meta.index < 0 || meta.index >= meta.total || (meta.kind === 'operation'
        && (meta.total !== 1 || meta.index !== 0 || !/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(meta.id)))) fail();
  }
  function inventory(records) {
    if (!Array.isArray(records) || !records.length || records.length > MAX_RECORDS) fail();
    const groups = new Map(); let bytes = 0;
    for (const record of records) {
      if (!exact(record, ['meta', 'bytes', 'links']) || !(record.bytes instanceof Uint8Array)
        || !record.bytes.length || record.bytes.length > LIMIT || !Array.isArray(record.links)
        || record.links.length > MAX_RECORDS || new Set(record.links).size !== record.links.length) fail();
      metadata(record.meta); bytes += record.bytes.length;
      if (bytes > MAX_BYTES) fail();
      const { id, kind, revision, total, index } = record.meta;
      if (!groups.has(id)) groups.set(id, []);
      const group = groups.get(id), first = group[0];
      if (index !== group.length || (first && (first.meta.kind !== kind || kind !== 'blob'
        || first.meta.revision !== revision || first.meta.total !== total
        || canonical(first.links) !== canonical(record.links)))) fail();
      group.push(record);
    }
    for (const record of records) {
      if (groups.get(record.meta.id).length !== record.meta.total) fail();
      for (const link of record.links) if (!identifier(link) || !groups.has(link) || link === record.meta.id) fail();
    }
    return groups;
  }
  async function description(headerHash, records, envelopes) {
    const groups = inventory(records), descriptors = [], blobs = [];
    for (let i = 0; i < records.length; i++) {
      const { meta, bytes, links } = records[i];
      descriptors.push({ meta, links, size: bytes.length, sha256: await digest(bytes), envelopeHash: await hashValue(envelopes[i]) });
    }
    for (const [id, group] of groups) {
      if (group[0].meta.kind !== 'blob') continue;
      const size = group.reduce((sum, item) => sum + item.bytes.length, 0), bytes = new Uint8Array(size);
      let offset = 0;
      try {
        for (const item of group) { bytes.set(item.bytes, offset); offset += item.bytes.length; }
        blobs.push({ id, revision: group[0].meta.revision, total: group.length, size, sha256: await digest(bytes) });
      } finally { bytes.fill(0); }
    }
    return { version: VERSION, headerHash, records: descriptors, blobs };
  }
  function validateArchive(archive) {
    if (!exact(archive, ['version', 'header', 'manifest', 'records']) || archive.version !== VERSION
      || !Array.isArray(archive.records) || !archive.records.length || archive.records.length > MAX_RECORDS) fail();
    let encryptedBytes = 0;
    for (const envelope of [archive.manifest, ...archive.records]) {
      if (!exact(envelope, ['meta', 'wrapped', 'iv', 'ciphertext']) || typeof envelope.ciphertext !== 'string'
        || envelope.ciphertext.length > 2 * (LIMIT + 16) || envelope.ciphertext.length < 32
        || envelope.ciphertext.length % 2 || !/^[a-f0-9]+$/.test(envelope.ciphertext)) fail();
      encryptedBytes += envelope.ciphertext.length / 2;
    }
    if (encryptedBytes > MAX_BYTES + LIMIT + (MAX_RECORDS + 1) * 16) fail();
    for (const envelope of archive.records) metadata(envelope.meta);
  }
  async function seal(session, suppliedHeader, suppliedRecords) {
    const header = clone(suppliedHeader), records = clone(suppliedRecords);
    let manifestBytes;
    try {
      if (canonical(header) !== canonical(session.header())) fail();
      inventory(records);
      const headerHash = await hashValue(header), envelopes = [];
      for (const record of records) envelopes.push(await session.encrypt(record.meta, record.bytes));
      manifestBytes = encoder.encode(canonical(await description(headerHash, records, envelopes)));
      if (manifestBytes.length > LIMIT) fail();
      return { version: VERSION, header, manifest: await session.encrypt(manifestMeta(headerHash), manifestBytes), records: envelopes };
    } catch { return fail(); } finally {
      manifestBytes?.fill(0);
      if (Array.isArray(records)) for (const record of records) {
        if (record?.bytes instanceof Uint8Array) record.bytes.fill(0);
      }
    }
  }
  async function restore(suppliedArchive, suppliedScope, suppliedCredential, signal) {
    const archive = clone(suppliedArchive), scope = clone(suppliedScope), credential = clone(suppliedCredential);
    const records = []; let session, manifestBytes, complete = false;
    const active = () => { if (signal?.aborted) fail(); };
    try {
      active(); validateArchive(archive);
      const headerHash = await hashValue(archive.header);
      session = await VaultCrypto.unwrap(archive.header, scope, credential); active();
      manifestBytes = await session.decrypt(archive.manifest, manifestMeta(headerHash)); active();
      const manifestText = decoder.decode(manifestBytes), manifest = JSON.parse(manifestText);
      if (!exact(manifest, ['version', 'headerHash', 'records', 'blobs']) || manifest.version !== VERSION
        || manifest.headerHash !== headerHash || !Array.isArray(manifest.records)
        || manifest.records.length !== archive.records.length || !Array.isArray(manifest.blobs)) fail();
      for (let i = 0; i < archive.records.length; i++) {
        const expected = manifest.records[i], envelope = archive.records[i];
        if (!exact(expected, ['meta', 'links', 'size', 'sha256', 'envelopeHash'])
          || !positive(expected.size) || expected.size > LIMIT || !hash(expected.sha256) || !hash(expected.envelopeHash)
          || canonical(expected.meta) !== canonical(envelope.meta)
          || expected.envelopeHash !== await hashValue(envelope)) fail();
        const bytes = await session.decrypt(envelope, expected.meta);
        records.push({ meta: expected.meta, bytes, links: expected.links }); active();
        if (bytes.length !== expected.size || await digest(bytes) !== expected.sha256) fail();
      }
      const verified = await description(headerHash, records, archive.records); active();
      if (canonical(verified) !== manifestText) fail();
      complete = true; return { header: archive.header, records };
    } catch { return fail(); } finally {
      session?.lock(); manifestBytes?.fill(0);
      if (!complete) for (const record of records) record.bytes.fill(0);
    }
  }
  async function rotate(suppliedArchive, suppliedScope, suppliedCredential, newPhrase, signal) {
    const archive = clone(suppliedArchive), scope = clone(suppliedScope), credential = clone(suppliedCredential);
    let verified, rotated, checked, manifestBytes;
    const active = () => { if (signal?.aborted) fail(); };
    try {
      active(); verified = await restore(archive, scope, credential, signal);
      rotated = await VaultCrypto.rewrap(archive.header, scope, credential, newPhrase); active();
      const binding = await hashValue(rotated.header);
      manifestBytes = encoder.encode(canonical(await description(binding, verified.records, archive.records)));
      const manifest = await rotated.session.encrypt(manifestMeta(binding), manifestBytes); active();
      const candidate = { ...archive, header: rotated.header, manifest };
      checked = await restore(candidate, scope, { passphrase: newPhrase }, signal); active();
      return candidate;
    } catch { return fail(); } finally {
      rotated?.session.lock(); manifestBytes?.fill(0);
      for (const result of [verified, checked]) if (result) for (const record of result.records) record.bytes.fill(0);
    }
  }
  globalThis.VaultPackage = Object.freeze({ seal, restore, rotate, PackageError });
})();
