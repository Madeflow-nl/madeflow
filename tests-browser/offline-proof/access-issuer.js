// Uitsluitend Node-testfixture; geen productieauth en nooit een browserasset.
const { generateKeyPairSync, sign } = require('node:crypto');
function issuer() {
  const { privateKey, publicKey } = generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
  const trust = Object.freeze({ issuer: 'offline-proof-issuer', kid: 'proof-key-1',
    spki: publicKey.export({ type: 'spki', format: 'der' }).toString('hex') });
  const signed = (payload, dsaEncoding = 'ieee-p1363') => ({ alg: 'ES256', kid: trust.kid, payload,
    signature: sign('sha256', Buffer.from(payload, 'utf8'), { key: privateKey, dsaEncoding }).toString('hex') });
  return Object.freeze({ trust, sign: signed, issue(context, issuedAt, reauthAt, sessionExpiresAt) {
    if (![issuedAt, reauthAt, sessionExpiresAt].every(value => Number.isSafeInteger(value) && value >= 0)
      || reauthAt > issuedAt || reauthAt > Number.MAX_SAFE_INTEGER - 1209600000
      || Math.min(reauthAt + 1209600000, sessionExpiresAt) <= issuedAt) throw new Error('Ongeldige expliciete sessietijden');
    return signed(JSON.stringify({ ...structuredClone(context), protocol_version: 1, kind: 'lease', issuer: trust.issuer,
      kid: trust.kid, algorithm: 'ES256', audience: 'backoffice-offline', issued_at: issuedAt, reauth_at: reauthAt,
      session_expires_at: sessionExpiresAt, expires_at: Math.min(reauthAt + 1209600000, sessionExpiresAt) }));
  } });
}
module.exports = { issuer };
