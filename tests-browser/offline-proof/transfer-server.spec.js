// Node-proef voor de overdrachtsserver; geen browser nodig, dus eenmaal op het Chromium-project.
const { test, expect } = require('@playwright/test');
const { mkdtempSync, readdirSync, readFileSync } = require('node:fs');
const { join } = require('node:path');
const { spawn } = require('node:child_process');
const { createPublicKey, verify } = require('node:crypto');
const { open, keys, exportKeys, TTL } = require('./transfer-server');
const now = Date.UTC(2026, 10, 7, 12), A = 'http://127.0.0.1:41001', B = 'http://localhost:41002';
const context = (extra = {}) => ({ tenant: 'tenant-a', actor: 'actor-a', source_origin: A, source_workspace: 'workspace-a',
  target_origin: B, target_installation: 'installation-b', manifest_sha256: 'ab'.repeat(32), generation: 2, ...extra });
const request = (importId, extra = {}) => ({ target_installation: 'installation-b', target_origin: B, import_id: importId, manifest_sha256: 'ab'.repeat(32), ...extra });
const IMPORT = ['11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'];
const registry = () => mkdtempSync('/private/tmp/offline-transfer-registry-');
const code = fn => { try { fn(); return 'ACCEPTED'; } catch (e) { return e.code ?? e.message; } };
const payload = raw => { const e = JSON.parse(raw), key = createPublicKey({ key: Buffer.from(server.trust.spki, 'hex'), format: 'der', type: 'spki' });
  expect(verify('sha256', Buffer.from(e.payload), { key, dsaEncoding: 'ieee-p1363' }, Buffer.from(e.signature, 'hex'))).toBe(true); return JSON.parse(e.payload); };
let server;
const child = (dir, pem, script) => new Promise(done => {
  const p = spawn(process.execPath, ['-e', script], { cwd: __dirname, env: { PATH: process.env.PATH, DIR: dir, KEYS: JSON.stringify(pem) }, stdio: ['ignore', 'pipe', 'pipe'] });
  let out = ''; p.stdout.on('data', d => { out += d; }); p.on('close', (status, signal) => done({ status, signal, out }));
});
const PRELUDE = "const t=require('./transfer-server'),s=t.open(process.env.DIR,t.importKeys(JSON.parse(process.env.KEYS))";

test('ticket wordt precies eenmaal geconsumeerd, bevestiging en voltooiing zijn duurzaam en idempotent', ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'Node-proef eenmaal');
  const dir = registry(), k = keys(); server = open(dir, k);
  const ticket = server.issue(context(), now), t = payload(ticket);
  expect(t).toMatchObject({ kind: 'transfer-ticket', ...context(), issued_at: now, expires_at: now + TTL });
  expect(code(() => server.complete(ticket, IMPORT[0]))).toBe('not-consumed');
  const first = server.consume(ticket, request(IMPORT[0]), now + 1000);
  expect(payload(first)).toMatchObject({ kind: 'transfer-consumed', ticket_id: t.ticket_id, ...request(IMPORT[0]), consumed_at: now + 1000 });
  // Kwijtgeraakt antwoord: dezelfde combinatie krijgt exact dezelfde bytes, ook na expiry en na heropenen.
  expect(server.consume(ticket, request(IMPORT[0]), now + 2000)).toEqual(first);
  expect(server.consume(ticket, request(IMPORT[0]), now + TTL + 5000)).toEqual(first);
  const reopened = open(dir, k); expect(reopened.consume(ticket, request(IMPORT[0]), now + 99 * TTL)).toEqual(first);
  const refused = { otherImport: code(() => server.consume(ticket, request(IMPORT[1]), now + 3000)),
    otherInstallation: code(() => server.consume(ticket, request(IMPORT[0], { target_installation: 'installation-c' }), now)),
    otherOrigin: code(() => server.consume(ticket, request(IMPORT[0], { target_origin: 'http://localhost:41003' }), now)),
    otherManifest: code(() => server.consume(ticket, request(IMPORT[0], { manifest_sha256: 'cd'.repeat(32) }), now)),
    badImport: code(() => server.consume(ticket, request('not-a-uuid'), now)),
    forged: code(() => server.consume(Buffer.from(ticket.toString().replace('tenant-a', 'tenant-b')), request(IMPORT[0]), now)),
    otherKey: code(() => open(registry(), keys()).consume(ticket, request(IMPORT[0]), now)),
    completeOther: code(() => server.complete(ticket, IMPORT[1])) };
  expect(refused).toEqual({ otherImport: 'consumed', otherInstallation: 'binding', otherOrigin: 'binding', otherManifest: 'binding',
    badImport: 'request', forged: 'signature', otherKey: 'signature', completeOther: 'not-consumed' });
  expect(server.status(ticket)).toEqual({ consumed: true, completed: null });
  const done = server.complete(ticket, IMPORT[0]);
  expect(payload(done)).toEqual({ kind: 'transfer-completed', ticket_id: t.ticket_id, import_id: IMPORT[0], target_installation: 'installation-b', manifest_sha256: 'ab'.repeat(32) });
  expect(reopened.complete(ticket, IMPORT[0])).toEqual(done); expect(open(dir, k).status(ticket)).toEqual({ consumed: true, completed: done });
  // Ongebruikt verlopen ticket weigert; een nieuw ticket na hercontrole werkt, het oude blijft dicht.
  const stale = server.issue(context(), now);
  expect(code(() => server.consume(stale, request(IMPORT[1]), now + TTL))).toBe('expired');
  const renewed = server.issue(context(), now + TTL);
  expect(payload(server.consume(renewed, request(IMPORT[1]), now + TTL + 1)).ticket_id).toBe(payload(renewed).ticket_id);
  expect(code(() => server.consume(stale, request(IMPORT[1]), now + TTL))).toBe('expired');
  expect(code(() => server.issue(context({ target_origin: A }), now))).toBe('context');
  expect(readdirSync(dir).filter(n => n.startsWith('.'))).toEqual([]);
  console.info('TRANSFER SERVER EVIDENCE ' + JSON.stringify({ refused, files: readdirSync(dir).sort().length }));
});

test('twee echte processen tegelijk: per ticket precies één import wint; SIGKILL vóór link laat niets geldigs achter', async ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'Node-proef eenmaal');
  const dir = registry(), k = keys(), pem = exportKeys(k); server = open(dir, k);
  const tickets = Array.from({ length: 20 }, () => server.issue(context(), now).toString());
  const race = i => `${PRELUDE});const r=[];for(const x of ${JSON.stringify(tickets)}){try{r.push(JSON.parse(JSON.parse(s.consume(x,${JSON.stringify(request(IMPORT[i]))},${now + 1})).payload).import_id)}catch(e){r.push(e.code)}}console.log(JSON.stringify(r))`;
  const [a, b] = await Promise.all([child(dir, pem, race(0)), child(dir, pem, race(1))]);
  expect([a.status, b.status]).toEqual([0, 0]);
  const ra = JSON.parse(a.out), rb = JSON.parse(b.out);
  ra.forEach((x, i) => expect([x, rb[i]]).toEqual(x === IMPORT[0] ? [IMPORT[0], 'consumed'] : ['consumed', IMPORT[1]]));
  for (const [i, x] of tickets.entries()) expect(payload(server.consume(x, request(ra[i] === 'consumed' ? IMPORT[1] : IMPORT[0]), now + 2)).ticket_id).toBe(payload(x).ticket_id);
  // Crash vlak vóór de atomaire link: geen registratie, alleen een genegeerde tempfile; daarna normaal consumeren.
  const crash = server.issue(context(), now).toString();
  const killed = await child(dir, pem, `${PRELUDE},p=>{if(p==='before-link')process.kill(process.pid,'SIGKILL')});s.consume(${JSON.stringify(crash)},${JSON.stringify(request(IMPORT[0]))},${now + 1})`);
  expect(killed.signal).toBe('SIGKILL');
  const orphans = readdirSync(dir).filter(n => n.startsWith('.'));
  expect(orphans).toHaveLength(1); expect(server.status(crash)).toEqual({ consumed: false, completed: null });
  const after = server.consume(crash, request(IMPORT[1]), now + 2);
  expect(payload(after).import_id).toBe(IMPORT[1]); expect(readFileSync(join(dir, payload(crash).ticket_id + '.consumed')).length).toBeGreaterThan(0);
  console.info('TRANSFER RACE EVIDENCE ' + JSON.stringify({ tickets: 20, winsA: ra.filter(x => x === IMPORT[0]).length, winsB: rb.filter(x => x === IMPORT[1]).length, killed: killed.signal, orphans: orphans.length }));
});
