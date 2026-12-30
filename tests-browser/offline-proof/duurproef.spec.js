// Zelftest van de C18-duurproef-CLI: start, koude offline check, te vroege finish en misbruik falen; nooit een PASS.
const { test, expect } = require('@playwright/test');
const { mkdtempSync, symlinkSync, readFileSync, writeFileSync, appendFileSync } = require('node:fs');
const { join } = require('node:path');
const { spawn } = require('node:child_process');
const BROWSERS = process.env.PLAYWRIGHT_BROWSERS_PATH;
const run = (args, env) => new Promise(done => {
  const p = spawn(process.execPath, [join(__dirname, 'duurproef.js'), ...args], { cwd: __dirname, stdio: ['ignore', 'pipe', 'pipe'],
    env: { PATH: process.env.PATH, HOME: process.env.HOME, TMPDIR: process.env.TMPDIR, ...env } });
  let out = ''; p.stdout.on('data', d => { out += d; }); p.stderr.on('data', d => { out += d; }); p.on('close', status => done({ status, out }));
});

test('duurproef: start en koude offline check slagen, te vroeg of gemanipuleerd nooit', async ({}, info) => {
  test.skip(info.project.name !== 'chromium', 'CLI start zelf beide engines; eenmaal');
  test.setTimeout(300_000);
  const base = mkdtempSync(join(info.outputPath(''), 'run-')), browsers = join(base, 'browsers'), dir = join(base, 'proef');
  symlinkSync(BROWSERS, browsers);
  const env = { PLAYWRIGHT_BROWSERS_PATH: browsers, DUURPROEF_SELFTEST_NET: '0' }, port = String(47000 + Math.floor(Math.random() * 900));
  expect((await run(['start', '--dir', dir, '--port', port], { PLAYWRIGHT_BROWSERS_PATH: '/private/tmp/offline-c08-browsers', DUURPROEF_SELFTEST_NET: '0' })).out).toContain('duurzaam absoluut pad');
  const started = await run(['start', '--dir', dir, '--port', port], env); expect(started.out).toContain('DUURPROEF GESTART'); expect(started.status).toBe(0);
  expect((await run(['start', '--dir', dir, '--port', port], env)).status).toBe(2);
  const checked = await run(['check', '--dir', dir], env); expect(checked.out).toContain('"ok":true'); expect(checked.status).toBe(0);
  const journal = () => JSON.parse(readFileSync(join(dir, 'journal.json'), 'utf8'));
  expect(Object.values(journal().entries[1].engines).map(e => e.problems)).toEqual([[], []]);
  expect(journal().entries[1].engines.webkit.panel).toContain('Offline toegang tot');
  // Te vroeg: finish faalt; zelftestmodus kan ook later nooit slagen.
  const early = await run(['finish', '--dir', dir], env); expect(early.status).toBe(1); expect(early.out).toContain('"pass":false');
  // Systeemklok en netwerktijd lopen een dag uiteen: meting faalt.
  const drift = await run(['check', '--dir', dir], { ...env, DUURPROEF_SELFTEST_NET: String(-86400000) });
  expect(drift.status).toBe(1); expect(journal().entries.at(-1).ok).toBe(false);
  // Echte modus op een zelftestjournaal en een gewijzigd bevroren bestand worden geweigerd.
  expect((await run(['check', '--dir', dir], { PLAYWRIGHT_BROWSERS_PATH: browsers })).out).toContain('zelftestmodus');
  appendFileSync(join(dir, 'frozen', 'status.js'), '\n');
  const tampered = await run(['check', '--dir', dir], env); expect(tampered.status).toBe(2); expect(tampered.out).toContain('bevroren bestand gewijzigd');
  writeFileSync(info.outputPath('journal.json'), readFileSync(join(dir, 'journal.json')));
  console.info('DUURPROEF SELFTEST ' + JSON.stringify({ entries: journal().entries.map(e => [e.kind, e.ok]), verdict: journal().verdict }));
});
