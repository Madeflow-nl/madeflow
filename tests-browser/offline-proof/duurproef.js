// C18-duurproef: zeven echte dagen op één bevroren proefversie. Alleen synthetische data, geen productie.
// Gebruik: node duurproef.js start|check|finish --dir <map> [--port <poort>]; zie docs/research/backoffice-offline/DUURPROEF.md.
const playwright = require('@playwright/test');
const fs = require('node:fs'), path = require('node:path'), os = require('node:os'), http = require('node:http');
const { createHash } = require('node:crypto');
const { execFileSync } = require('node:child_process');
const { issuer } = require('./access-issuer');
const DAY = 86400000, WEEK = 7 * DAY, DRIFT = 10 * 60000, ROWS = 200, ENGINES = ['chromium', 'webkit'];
const ASSETS = ['storage', 'status', 'access', 'freshness', 'vault-crypto', 'vault-pages', 'pages-fixture'].map(n => n + '.js');
const FROZEN = ['fixture.html', 'worker.js', 'access-issuer.js', 'duurproef.js', ...ASSETS];
const SCOPE = { tenant: 'tenant-a', actor: 'actor-a', workspace: 'workspace-a' }, QUERY = '?tenant=tenant-a&actor=actor-a';
const SELECTION = { scope: SCOPE, collection: '00000000-0000-4000-8000-000000000180', generation: 1 };
const CSP = "default-src 'none'; script-src 'self' 'unsafe-inline'; worker-src 'self'; connect-src 'self'; style-src 'unsafe-inline'";
const PLAYWRIGHT = require('@playwright/test/package.json').version, sha = b => createHash('sha256').update(b).digest('hex');
const fail = message => { throw new Error('DUURPROEF GEWEIGERD: ' + message); };

function args() {
  const [command, ...rest] = process.argv.slice(2), options = {};
  for (let i = 0; i < rest.length; i += 2) options[rest[i]] = rest[i + 1];
  if (!['start', 'check', 'finish'].includes(command) || !options['--dir'] || Object.keys(options).some(k => !['--dir', '--port'].includes(k))) {
    fail('gebruik: node duurproef.js start|check|finish --dir <map> [--port <poort>]');
  }
  const port = Number(options['--port'] ?? 47817);
  if (!Number.isInteger(port) || port < 1024 || port > 65535) fail('ongeldige poort');
  return { command, dir: path.resolve(options['--dir']), port };
}
function browsersPath() {
  const p = process.env.PLAYWRIGHT_BROWSERS_PATH;
  if (!p || !path.isAbsolute(p) || /^\/(private\/)?tmp\//.test(p + '/')) fail('PLAYWRIGHT_BROWSERS_PATH moet een duurzaam absoluut pad buiten /tmp zijn');
  return p;
}
function save(dir, journal) {
  const file = path.join(dir, 'journal.json'), temp = file + '.tmp', fd = fs.openSync(temp, 'w', 0o600);
  try { fs.writeSync(fd, JSON.stringify(journal, null, 2) + '\n'); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
  fs.renameSync(temp, file); const d = fs.openSync(dir, 'r'); try { fs.fsyncSync(d); } finally { fs.closeSync(d); }
}
// Onafhankelijke tijd: alleen de Date-header van een HEAD-verzoek, zonder side-effects.
// DUURPROEF_SELFTEST_NET (verschuiving in ms of 'none') is uitsluitend voor de zelftest; zo'n journaal kan nooit slagen.
const SELFTEST = process.env.DUURPROEF_SELFTEST_NET;
async function networkTime() {
  if (SELFTEST !== undefined) return SELFTEST === 'none' ? null : Date.now() + Number(SELFTEST);
  try { const r = await fetch('https://www.apple.com/', { method: 'HEAD', redirect: 'manual', signal: AbortSignal.timeout(10000) });
    const t = Date.parse(r.headers.get('date') ?? ''); return Number.isFinite(t) ? t : null; } catch { return null; }
}
function serve(frozen, port) {
  const files = Object.fromEntries(FROZEN.map(n => [n, fs.readFileSync(path.join(frozen, n), 'utf8')]));
  const shell = files['fixture.html'].replace('<script>', ASSETS.map(n => `<script src="/${n}"></script>`).join('\n') + '\n<script>');
  const worker = `self.PROOF_ASSETS = ${JSON.stringify(ASSETS.map(n => '/' + n))};\nself.PROOF_RESOURCES = [];\n` + files['worker.js'];
  const routes = new Map([['/', shell], ['/orders', shell], ['/fixture.html', shell], ['/worker.js', worker], ...ASSETS.map(n => ['/' + n, files[n]])]);
  const server = http.createServer((req, res) => {
    const p = req.url.split('?')[0], ok = req.method === 'GET' && routes.has(p);
    res.writeHead(ok ? 200 : 404, { 'Content-Type': p.endsWith('.js') ? 'text/javascript' : 'text/html; charset=utf-8',
      'Cache-Control': 'no-store', 'Content-Security-Policy': CSP, 'X-Proof-Shell': p.endsWith('.js') ? '' : 'c08-v1' });
    res.end(ok ? routes.get(p) : 'Niet beschikbaar.');
  });
  return new Promise((resolve, reject) => { server.once('error', reject); server.listen(port, '127.0.0.1', () => resolve(server)); });
}
async function launch(dir, engine, offline) {
  return playwright[engine].launchPersistentContext(path.join(dir, 'profile-' + engine), { headless: true, offline, serviceWorkers: 'allow' });
}
// Lezen, rekenen en status in de pagina; alles uit de eigen browseropslag van dit profiel.
async function inspect(page, j, engine, edit) {
  return page.evaluate(async ({ SCOPE, SELECTION, ROWS, trust, expected, credential, edit }) => {
    const hex = async s => [...new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s)))].map(b => b.toString(16).padStart(2, '0')).join('');
    const db = await new Promise((ok, no) => { const r = indexedDB.open('offline-duurproef-v1', 1); r.onupgradeneeded = () => r.result.createObjectStore('proof'); r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
    const kept = await new Promise((ok, no) => { const r = db.transaction('proof').objectStore('proof').get('credentials'); r.onsuccess = () => ok(r.result ?? null); r.onerror = () => no(r.error); }); db.close();
    const store = await ProofStore.open(SCOPE), rows = [];
    for (let i = 0; i < ROWS; i++) { const v = await store.read('order-' + i); rows.push(v?.base ?? null); }
    if (edit) await store.edit(edit.objectId, 'base-1', 0, edit.operationId, edit.value);
    const pending = (await store.pending()).map(r => ({ operationId: r.operationId, objectId: r.objectId, value: r.value })).sort((a, b) => a.operationId < b.operationId ? -1 : 1);
    const pages = await PagesFixture.open(SELECTION); let summary = null;
    try { summary = await VaultPages.verify(pages.source, SELECTION, credential); } catch (e) { summary = { error: e.name }; } finally { pages.close(); }
    const now = Date.now(); let access = null, age = null;
    try { const v = await AccessProof.create(trust, expected), lease = await v.verify(kept.lease, now); access = v.status(lease, now, await store.ready()); } catch { access = null; }
    try { const f = await FreshnessProof.create(trust, SCOPE); age = await f.verify(kept.snapshot, await store.head(), now); } catch { age = null; }
    const host = document.createElement('header'), input = document.createElement('input'), error = document.createElement('p'); document.body.prepend(host); document.body.append(input, error);
    const indicator = ProofStatus.mount({ host, store, input, error, access: { verifier: await AccessProof.create(trust, expected), lease: () => kept.lease, now: Date.now },
      freshness: { verifier: await FreshnessProof.create(trust, SCOPE), statement: () => kept.snapshot, now: Date.now } });
    await indicator.refresh(); host.querySelector('button').click(); const panel = host.querySelector('section').innerText; indicator.destroy(); store.close();
    return { shell: document.querySelector('#status').textContent, baseHash: await hex(JSON.stringify(rows)),
      sum: rows.reduce((t, r) => t + (r?.quantity ?? 0), 0), pending, pages: summary && { recordCount: summary.recordCount, rootHash: summary.rootHash, error: summary.error },
      access: access && { remaining: access.remaining, ready: access.ready }, age: age && age.age, panel, at: now };
  }, { SCOPE, SELECTION, ROWS, trust: j.trust, expected: { ...j.context, origin: j.origin }, credential: j.engines[engine].credential, edit });
}
function judge(j, engine, r, pending) {
  const e = j.engines[engine], problems = [];
  if (r.shell !== 'Proef gereed') problems.push('shell niet uit eigen cache');
  if (r.baseHash !== e.baseHash || r.sum !== e.sum) problems.push('basis of som afwijkend');
  if (JSON.stringify(r.pending) !== JSON.stringify(pending)) problems.push('wachtrij afwijkend');
  if (r.pages?.recordCount !== 257 || r.pages?.rootHash !== e.rootHash) problems.push('versleutelde pagina\'s afwijkend');
  if (!r.access || r.access.remaining !== j.leaseExpires - r.at) problems.push('lease niet geldig');
  if (r.age !== r.at - j.startedAt) problems.push('gegevensouderdom niet bevestigd');
  return problems;
}
async function check(dir, j, kind) {
  for (const n of FROZEN) if (sha(fs.readFileSync(path.join(dir, 'frozen', n))) !== j.files[n]) fail('bevroren bestand gewijzigd: ' + n);
  if (sha(fs.readFileSync(__filename)) !== j.files['duurproef.js']) fail('dit script wijkt af van de bevroren versie');
  if (browsersPath() !== j.browsersPath || PLAYWRIGHT !== j.playwright) fail('andere browserlocatie of Playwright-versie');
  if ((SELFTEST !== undefined) !== j.selftest) fail('zelftestmodus wijkt af van de start');
  const last = j.entries.at(-1), at = Date.now(), net = await networkTime();
  if (at <= last.at) fail('systeemklok niet verder dan vorige meting');
  const anchor = j.entries.findLast(x => x.net !== null);
  const drift = net !== null && anchor ? Math.abs((at - anchor.at) - (net - anchor.net)) : null;
  const n = j.entries.filter(x => x.kind !== 'start').length + 1, edit = { operationId: 'operation-day-' + n, objectId: 'order-' + n, value: { quantity: 1000 + n } };
  const entry = { kind, at, net, drift, engines: {}, ok: drift === null || drift <= DRIFT };
  for (const engine of ENGINES) {
    const context = await launch(dir, engine, true);
    try {
      const version = context.browser()?.version() ?? null, page = await context.newPage();
      await page.goto(j.origin + '/orders' + QUERY); await page.waitForFunction(() => document.querySelector('#status').textContent !== 'Niet voorbereid', null, { timeout: 15000 }).catch(() => {});
      const pending = [...j.engines[engine].pending, { ...edit }].sort((a, b) => a.operationId < b.operationId ? -1 : 1);
      const r = await inspect(page, j, engine, edit), problems = judge(j, engine, r, pending);
      if (version !== j.engines[engine].version) problems.push('andere browserversie');
      await page.screenshot({ path: path.join(dir, `${kind}-${n}-${engine}.png`) });
      entry.engines[engine] = { problems, version, remainingDays: r.access && r.access.remaining / DAY, ageDays: r.age && r.age / DAY, panel: r.panel };
      if (problems.length) entry.ok = false; else j.engines[engine].pending = pending;
    } finally { await context.close(); }
  }
  j.entries.push(entry); save(dir, j); return entry;
}
async function start(dir, port) {
  const browsers = browsersPath(), root = execFileSync('git', ['rev-parse', '--show-toplevel'], { cwd: __dirname, encoding: 'utf8' }).trim();
  if (SELFTEST === undefined && execFileSync('git', ['status', '--porcelain', '--', __dirname], { cwd: root, encoding: 'utf8' }).trim()) fail('proefmap heeft ongecommitte wijzigingen');
  const net = await networkTime(); if (net === null) fail('geen onafhankelijke netwerktijd bij de start');
  fs.mkdirSync(dir, { mode: 0o700 }); fs.mkdirSync(path.join(dir, 'frozen'), { mode: 0o700 });
  for (const n of FROZEN) fs.copyFileSync(path.join(__dirname, n), path.join(dir, 'frozen', n));
  const at = Date.now(), origin = `http://127.0.0.1:${port}`, signing = issuer();
  const context = { ...SCOPE, installation: 'duurproef-mac', scope_version: 1, challenge: sha('duurproef:' + at) };
  const lease = signing.issue({ ...context, origin }, at, at, at + 30 * DAY);
  const snapshot = signing.sign(JSON.stringify({ kind: 'base-snapshot', ...SCOPE, generation: 'base-1', cursor: 1, as_of: at }));
  const j = { version: 1, commit: execFileSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).trim(), os: os.version(), arch: os.arch(),
    node: process.version, playwright: PLAYWRIGHT, selftest: SELFTEST !== undefined, browsersPath: browsers, origin, trust: signing.trust, context, startedAt: at, leaseExpires: at + 14 * DAY,
    files: Object.fromEntries(FROZEN.map(n => [n, sha(fs.readFileSync(path.join(dir, 'frozen', n)))])), engines: {}, entries: [] };
  const server = await serve(path.join(dir, 'frozen'), port);
  try {
    for (const engine of ENGINES) {
      const ctx = await launch(dir, engine, false);
      try {
        const page = await ctx.newPage(); await page.goto(origin + QUERY);
        await page.getByRole('button', { name: 'Proef voorbereiden' }).click(); await page.locator('#status').filter({ hasText: 'Proef gereed' }).waitFor();
        const made = await page.evaluate(async ({ SCOPE, SELECTION, ROWS, lease, snapshot }) => {
          const store = await ProofStore.open(SCOPE), rows = Array.from({ length: ROWS }, (_, i) => ({ id: 'order-' + i, data: { quantity: i % 17 + 1 } }));
          await store.begin('base-1', 1, ROWS); await store.append('base-1', rows); await store.seal('base-1'); await store.activate('base-1', null); store.close();
          const db = await new Promise((ok, no) => { const r = indexedDB.open('offline-duurproef-v1', 1); r.onupgradeneeded = () => r.result.createObjectStore('proof'); r.onsuccess = () => ok(r.result); r.onerror = () => no(r.error); });
          await new Promise((ok, no) => { const tx = db.transaction('proof', 'readwrite', { durability: 'strict' }); tx.objectStore('proof').put({ lease, snapshot }, 'credentials'); tx.oncomplete = ok; tx.onabort = () => no(tx.error); }); db.close();
          return PagesFixture.create(SELECTION, 'Synthetische herstelzin voor de duurproef');
        }, { SCOPE, SELECTION, ROWS, lease, snapshot });
        j.engines[engine] = { version: ctx.browser()?.version() ?? null, credential: made.credential, rootHash: made.rootHash, pending: [] };
        const r = await inspect(page, j, engine, null);
        Object.assign(j.engines[engine], { baseHash: r.baseHash, sum: r.sum });
        const problems = judge(j, engine, r, []); if (problems.length) fail(engine + ': ' + problems.join(', '));
      } finally { await ctx.close(); }
    }
  } finally { await new Promise(r => server.close(r)); }
  j.entries.push({ kind: 'start', at, net, drift: null, ok: true }); save(dir, j);
}
async function main() {
  const { command, dir, port } = args();
  if (command === 'start') { await start(dir, port); console.info('DUURPROEF GESTART ' + dir); return; }
  const j = JSON.parse(fs.readFileSync(path.join(dir, 'journal.json'), 'utf8'));
  if (j.verdict?.pass) fail('al geslaagd afgerond');
  const entry = await check(dir, j, command);
  console.info('DUURPROEF ' + command.toUpperCase() + ' ' + JSON.stringify({ ok: entry.ok, drift: entry.drift, engines: Object.fromEntries(Object.entries(entry.engines).map(([k, v]) => [k, v.problems])) }));
  if (command === 'finish') {
    const start = j.entries[0], checks = j.entries.filter(e => e.kind === 'check'), days = new Set(checks.map(e => new Date(e.at).toDateString()));
    const verdict = { elapsedDays: (entry.at - start.at) / DAY, netElapsedDays: entry.net === null ? null : (entry.net - start.net) / DAY,
      checks: checks.length, distinctDays: days.size, allOk: j.entries.every(e => e.ok) };
    verdict.pass = verdict.allOk && entry.at - start.at >= WEEK && entry.net !== null && entry.net - start.net >= WEEK && days.size >= 3 && !j.selftest;
    j.verdict = verdict; save(dir, j); console.info('DUURPROEF RESULTAAT ' + JSON.stringify(verdict)); if (!verdict.pass) process.exitCode = 1;
  } else if (!entry.ok) process.exitCode = 1;
}
main().catch(e => { console.error(e.message); process.exitCode = 2; });
