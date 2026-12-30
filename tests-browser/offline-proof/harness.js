const playwright = require('@playwright/test');
const { expect } = playwright;
const { createServer } = require('node:http');
const { readFileSync } = require('node:fs');
const { createHash } = require('node:crypto');
const { join } = require('node:path');
const os = require('node:os');
const SCOPE = '?tenant=tenant-a&actor=actor-a';

const CSP = "default-src 'none'; script-src 'self' 'unsafe-inline'; worker-src 'self'; connect-src 'self'";

function proofRoutes(assets, resources) {
  const names = Object.keys(assets);
  if (names.some(name => !/^\/[a-z0-9-]+\.js$/.test(name) || name === '/worker.js')) throw new Error('Ongeldig proefassetpad');
  if (Object.entries(resources).some(([path, bytes]) => !/^\/documents\/[a-z0-9-]+$/.test(path)
    || !Buffer.isBuffer(bytes))) throw new Error('Ongeldig proefdocument');
  const scripts = names.map(name => `<script src="${name}"></script>`).join('\n');
  const shell = readFileSync(join(__dirname, 'fixture.html'), 'utf8').replace('<script>', scripts + '\n<script>');
  const worker = `self.PROOF_ASSETS = ${JSON.stringify(names)};\nself.PROOF_RESOURCES = ${JSON.stringify(Object.keys(resources))};\n`
    + readFileSync(join(__dirname, 'worker.js'), 'utf8');
  for (const [name, body] of Object.entries({ shell, worker, ...assets, ...resources })) {
    console.info(`SHA256 served ${name} ${createHash('sha256').update(body).digest('hex')}`);
  }
  return new Map([['/', shell], ['/klanten', shell], ['/orders', shell],
    ['/fixture.html', shell], ['/worker.js', worker], ...Object.entries(assets)]);
}

function resourceResponse(req, res, bytes, held, transfers) {
  const match = /^bytes=(\d+)-(\d+)$/.exec(req.headers.range || '');
  const start = Number(match?.[1]), requestedEnd = Number(match?.[2]);
  if (!match || !Number.isSafeInteger(start) || !Number.isSafeInteger(requestedEnd) || start > requestedEnd
    || start >= bytes.length || requestedEnd - start + 1 > 1024 * 1024) {
    res.writeHead(416, { 'Content-Range': `bytes */${bytes.length}`, 'Cache-Control': 'no-store' });
    res.end();
    return;
  }
  const end = Math.min(requestedEnd, bytes.length - 1), part = bytes.subarray(start, end + 1);
  transfers.push({ path: req.url.split('?')[0], range: req.headers.range });
  const fault = held.fault;
  held.fault = null;
  res.writeHead(fault === 'status' ? 200 : 206, { 'Content-Type': 'application/octet-stream', 'Content-Length': part.length,
    'Content-Range': fault === 'range' ? 'bytes 0-0/1' : `bytes ${start}-${end}/${bytes.length}`, 'Cache-Control': 'no-store' });
  if (held.armed === req.url.split('?')[0]) {
    held.armed = null;
    held.response = res;
    res.once('close', () => { if (held.response === res) held.response = null; });
    res.write(part.subarray(0, Math.floor(part.length / 2)));
  } else res.end(part);
}

async function startServer(assets, suppliedResources) {
  const routes = proofRoutes(assets, suppliedResources), requests = [], transfers = [];
  // Alleen de afzonderlijke statusproef heeft een eigen gescopeerd inline style-element.
  const csp = CSP + (Object.hasOwn(assets, '/status.js') ? "; style-src 'unsafe-inline'" : '');
  const resources = Object.fromEntries(Object.entries(suppliedResources).map(([path, bytes]) => [path, Buffer.from(bytes)]));
  const held = { armed: null, response: null, fault: null };
  const server = createServer((req, res) => {
    requests.push(`${req.method} ${req.url}`);
    const path = req.url.split('?')[0];
    if (req.method === 'GET' && Object.hasOwn(resources, path)) return resourceResponse(req, res, resources[path], held, transfers);
    const accepted = req.method === 'GET' && routes.has(path);
    res.writeHead(accepted ? 200 : 404, {
      'Content-Type': path.endsWith('.js') ? 'text/javascript' : 'text/html; charset=utf-8',
      'Cache-Control': 'no-store', 'Content-Security-Policy': csp,
      'X-Proof-Shell': path.endsWith('.js') ? '' : 'c08-v1',
    });
    res.end(accepted ? routes.get(path) : 'Niet beschikbaar in deze proef.');
  });
  let port = 0;
  const start = () => new Promise((resolve, reject) => {
    if (server.listening) return reject(new Error('Proefserver draait al'));
    const fail = error => { server.removeListener('listening', listening); reject(error); };
    const listening = () => { server.removeListener('error', fail); port = server.address().port; resolve(); };
    server.once('error', fail);
    server.once('listening', listening);
    server.listen(port, '127.0.0.1'); // Na stop exact de eigen poort, geen fallback bij bezetting.
  });
  await start();
  return {
    url: `http://127.0.0.1:${port}`, requests, transfers, start,
    holdResource: path => {
      if (!Object.hasOwn(resources, path) || held.armed || held.response) throw new Error('Ongeldige downloadpauze');
      held.armed = path;
    },
    interruptResource: () => {
      if (!held.response) throw new Error('Geen gepauzeerde download');
      const response = held.response;
      held.response = null;
      response.destroy();
    },
    faultResource: mode => {
      if (!['status', 'range'].includes(mode) || held.fault) throw new Error('Ongeldige antwoordfout');
      held.fault = mode;
    },
    stop: async () => {
      held.armed = null;
      held.fault = null;
      if (!server.listening) return;
      const closed = new Promise((resolve, reject) => server.close(e => e ? reject(e) : resolve()));
      server.closeAllConnections();
      await closed;
    },
  };
}

const test = playwright.test.extend({
  assets: [{}, { option: true }],
  resources: [{}, { option: true }],
  harness: async ({ assets, resources }, use, info) => {
    const server = await startServer(assets, resources); // Eigen listen(0), nooit een bestaande server hergebruiken.
    const contexts = [];
    const open = async (profile = 'prepared', offline = false) => {
      const context = await playwright[info.project.name].launchPersistentContext(
        info.outputPath(profile), {
          headless: true, offline, serviceWorkers: 'allow',
          env: Object.fromEntries(['PATH', 'HOME', 'TMPDIR'].filter(k => process.env[k])
            .map(k => [k, process.env[k]])),
        });
      contexts.push(context);
      context.on('page', page => {
        page.on('console', message => console.info(`PAGE ${message.type()}: ${message.text()}`));
        page.on('pageerror', error => console.info(`PAGE ERROR: ${error.message}`));
      });
      console.info(JSON.stringify({ engine: info.project.name, browser: context.browser().version(),
        node: process.version, os: os.version(), arch: os.arch(), profile: info.outputPath(profile), offline }));
      return context;
    };
    try {
      await use({ ...server, open });
    } finally {
      try {
        await Promise.all(contexts.map(c => c.close()));
      } finally {
        await server.stop();
      }
    }
  },
});

async function prepare(context, url) {
  const page = await context.newPage();
  await page.goto(url + SCOPE);
  await page.getByRole('button', { name: 'Proef voorbereiden' }).click();
  await expect(page.locator('#status')).toHaveText('Proef gereed');
  return page;
}

async function closeProcess(context) {
  const browser = context.browser();
  await context.close(); // Persistent context sluiten wacht op volledige browserproces-exit.
  expect(browser.isConnected()).toBe(false);
}

module.exports = { test, expect, prepare, closeProcess, SCOPE };
