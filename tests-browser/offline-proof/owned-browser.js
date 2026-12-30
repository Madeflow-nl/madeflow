// Eén eigen Node-worker en zijn door Playwright gestarte launchergroep; geen algemene procesbediening.
const { fork, execFile } = require('node:child_process');
const { readFileSync, mkdirSync, realpathSync } = require('node:fs');
const { join } = require('node:path');
const { createHash, randomUUID } = require('node:crypto');
const { promisify } = require('node:util');
const run = promisify(execFile), digest = path => createHash('sha256').update(readFileSync(path)).digest('hex');
const expected = {
  core: '2325ca4c1c83070e89dc49fb82525508f0a68e0cf12e2a624277968da216b7e0',
  utils: '75f1431ea7ee00b2b291a0a72d4fa1c07ae04d999f21a00cd03b8f454a5840fc',
  wrapper: 'a85baad3d8c07173ac387a59b41500c382b21ed692afe0964d29aac247ccc63b',
};
function sourceProof() {
  const core = join(__dirname, 'node_modules/playwright-core');
  if (process.platform !== 'darwin' || JSON.parse(readFileSync(join(core, 'package.json'))).version !== '1.64.0') throw new Error('Onbekende procesproefruntime');
  const actual = { core: digest(join(core, 'lib/coreBundle.js')), utils: digest(join(core, 'lib/utilsBundle.js')),
    wrapper: digest('/private/tmp/offline-c08-browsers/webkit-2370/pw_run.sh') };
  if (Object.keys(expected).some(k => actual[k] !== expected[k])) throw new Error('Playwright-procesbron wijkt af');
  return { ...actual, controller: digest(__filename), worker: digest(join(__dirname, 'owned-browser-worker.js')) };
}
// Samenhangende proceslifecycle: callbacks delen één eigendoms- en afsluitstatus.
async function openOwned(harness, info) {
  const sources = sourceProof(), engine = info.project.name, origin = harness.url;
  if (!['chromium', 'webkit'].includes(engine) || typeof origin !== 'string' || /^http:\/\/127\.0\.0\.1:[1-9][0-9]{0,4}$/.exec(origin)?.[0] !== origin
    || new URL(origin).port === '0') throw new Error('Alleen eigen loopbackproef toegestaan');
  const parent = info.outputPath(''); mkdirSync(parent, { recursive: true });
  const profile = join(realpathSync(parent), 'owned'); mkdirSync(profile, { mode: 0o700 }); // Bestaand profiel wordt nooit overgenomen.
  const env = Object.fromEntries(['PATH', 'HOME', 'TMPDIR'].filter(k => process.env[k]).map(k => [k, process.env[k]]));
  Object.assign(env, { PLAYWRIGHT_BROWSERS_PATH: '/private/tmp/offline-c08-browsers', DEBUG: 'pw:browser', DEBUG_COLORS: '0', DEBUG_HIDE_DATE: '1' });
  const child = fork(join(__dirname, 'owned-browser-worker.js'), [], { cwd: __dirname, execArgv: [], env, stdio: ['ignore', 'pipe', 'pipe', 'ipc'] });
  const pending = new Map(), waiting = new Set(); let sequence = 0, launches = 0, launchPid, exit, disconnected = false, owner, browserVersion;
  let scalarBarrier, scalarArmed = false, barrierClosed = false, barrierTerminal = false;
  let failure, closed = false, closing, crashRequested = false, killIssued = false, buffer = '', bytes = 0;
  const fail = error => { failure ||= error instanceof Error ? error : new Error(error); wake(); };
  function wake() { for (const item of [...waiting]) item.check(); }
  function until(predicate, label, timeout = 10_000, ignoreFailure = false) {
    return new Promise((resolve, reject) => {
      const item = { check: () => {
        if (failure && !ignoreFailure) finish(failure);
        else if (predicate()) finish();
      } };
      const finish = error => { clearTimeout(timer); waiting.delete(item); if (error) reject(error); else resolve(); };
      const timer = setTimeout(() => finish(new Error('Timeout eigen browser: ' + label)), timeout);
      waiting.add(item); item.check();
    });
  }
  function rpc(action, value) {
    if (!child.connected || closed || pending.size > 1 || ++sequence > 64) return Promise.reject(new Error('Eigen worker is niet beschikbaar'));
    return new Promise((resolve, reject) => {
      const id = sequence, timer = setTimeout(() => { pending.delete(id); reject(new Error('Timeout eigen worker: ' + action)); }, 15_000);
      pending.set(id, { resolve, reject, timer }); child.send({ id, action, value }, error => {
        if (error) { clearTimeout(timer); pending.delete(id); reject(error); }
      });
    });
  }
  child.on('error', fail);
  child.on('message', message => {
    try {
      if (!message || Buffer.byteLength(JSON.stringify(message)) > 4096) throw new Error('Ongeldig workerbericht');
      if (['barrier-returned', 'barrier-closed'].includes(message.event)) {
        if (Object.keys(message).sort().join(',') !== 'detail,event,nonce,phase' || !scalarBarrier || barrierTerminal
          || message.nonce !== scalarBarrier.nonce || message.phase !== scalarBarrier.phase || typeof message.detail !== 'string') throw new Error('Ongebonden barrièreafloop');
        barrierTerminal = true;
        if (message.event === 'barrier-returned') fail('Native crashbarrière werd vrijgegeven: ' + message.detail);
        else if (!killIssued && !closing) fail('Native crashbarrière eindigde vóór SIGKILL');
        else { barrierClosed = true; wake(); }
        return;
      }
      if (Object.keys(message).join(',') === 'event' && message.event === 'disconnected') {
        if (disconnected) throw new Error('Dubbele browserdisconnect'); disconnected = true; return wake();
      }
      if (!Number.isSafeInteger(message.id) || !pending.has(message.id)
        || Object.keys(message).sort().join(',') !== (Object.hasOwn(message, 'error') ? 'error,id' : 'id,value')) throw new Error('Onverwacht workerantwoord');
      const item = pending.get(message.id); pending.delete(message.id); clearTimeout(item.timer);
      if (Object.hasOwn(message, 'error')) item.reject(new Error(message.error)); else item.resolve(message.value);
    } catch (error) { fail(error); }
  });
  function line(text) {
    const launch = /^pw:browser <launched> pid=([1-9][0-9]*)$/.exec(text);
    if (launch) { launches++; if (launches !== 1) return fail('Meer dan één launcher'); launchPid = Number(launch[1]); wake(); }
    const ended = /^pw:browser \[pid=([1-9][0-9]*)\] <process did exit: exitCode=(null|-?[0-9]+), signal=(null|SIG[A-Z0-9]+)>$/.exec(text);
    if (ended) {
      if (Number(ended[1]) !== launchPid || exit) return fail('Onverwacht launcher-exitbewijs');
      exit = { code: ended[2] === 'null' ? null : Number(ended[2]), signal: ended[3] === 'null' ? null : ended[3] }; wake();
    }
  }
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', chunk => {
    if (failure) return;
    bytes += Buffer.byteLength(chunk); buffer += chunk;
    if (bytes > 2 * 1024 * 1024 || buffer.length > 65536) return fail('Te veel eigen procesoutput');
    let end; while ((end = buffer.indexOf('\n')) >= 0) { const text = buffer.slice(0, end); buffer = buffer.slice(end + 1); line(text); }
  });
  child.stdout.on('data', chunk => { if (failure) return; bytes += chunk.length; if (bytes > 2 * 1024 * 1024) fail('Te veel eigen procesoutput'); });
  child.on('close', () => {
    closed = true;
    for (const item of pending.values()) { clearTimeout(item.timer); item.reject(new Error('Eigen worker eindigde')); } pending.clear();
    if (!closing) fail('Eigen worker eindigde vóór afsluiting'); wake();
  });
  async function ownership() {
    if (failure || closed || child.exitCode !== null || child.signalCode !== null || !launchPid || launches !== 1 || exit || disconnected) throw new Error('Geen levende eigen browsergroep');
    const { stdout } = await run('/bin/ps', ['-p', String(launchPid), '-o', 'pid=,ppid=,pgid=,uid='], { timeout: 2000, maxBuffer: 4096 });
    const values = stdout.trim().split(/\s+/).map(Number), [pid, ppid, pgid, uid] = values;
    if (values.length !== 4 || !values.every(Number.isSafeInteger) || pid !== launchPid || pgid !== launchPid || ppid !== child.pid
      || uid !== process.getuid() || failure || closed || exit || disconnected || child.exitCode !== null || child.signalCode !== null) throw new Error('Procesgroep is niet meer aantoonbaar eigen');
    return { pid, ppid, pgid, uid };
  }
  const proof = () => ({ workerPid: child.pid, launchPid, launches, owner, exit, disconnected, browserVersion, barrier: scalarBarrier ? { ...scalarBarrier, closed: barrierClosed } : null, node: process.version, sources });
  async function close() {
    if (closing) return closing;
    closing = (async () => {
      try {
        if (!closed) {
          if (!exit && !failure) owner = await ownership();
          await rpc('stop', null); await until(() => closed, 'worker sluiten', 5000, true);
        }
        if (failure) throw failure;
        if (!exit || !disconnected) throw new Error('Browserafsluitbewijs ontbreekt');
        return proof();
      } finally {
        if (!closed) { child.kill('SIGTERM'); await until(() => closed, 'eigen worker cleanup', 5000, true); }
      }
    })();
    return closing;
  }
  const owned = { seedSchema: () => rpc('schemaSeed', null), seed: marker => rpc('seed', marker), seedScalar: () => rpc('scalarSeed', null), releaseScalar: () => rpc('scalarRelease', null),
    seedEntity: scenario => {
      if (!['entity-order-start', 'entity-order-send', 'entity-order-stage', 'entity-customer-accept', 'entity-order-resume', 'entity-order-delete'].includes(scenario)) return Promise.reject(new Error('Onbekende vaste entityproef'));
      return rpc('entitySeed', scenario);
    }, seedMutation: action => {
      if (!['start', 'append', 'send', 'prepare', 'replace', 'feed', 'issue'].includes(action)) return Promise.reject(new Error('Onbekende vaste mutatieproef'));
      return rpc('mutationSeed', action);
    }, armScalar: async phase => {
      if (scalarBarrier || closing || crashRequested || !['chains', 'transports', 'complete', 'start-first', 'start-second', 'start-complete',
        'append-first', 'append-complete', 'send-first', 'send-complete', 'prepare-first', 'prepare-second', 'prepare-complete',
        'replace-first', 'replace-second', 'replace-third', 'replace-complete', 'feed-first', 'feed-complete',
        'issue-first', 'issue-second', 'issue-complete', 'entity-order-start-first', 'entity-order-start-second', 'entity-order-start-complete',
        'entity-order-send-first', 'entity-order-send-complete', 'entity-order-stage-first', 'entity-order-stage-complete',
        'entity-customer-accept-first', 'entity-customer-accept-second', 'entity-customer-accept-third', 'entity-customer-accept-complete',
        'entity-order-resume-first', 'entity-order-resume-second', 'entity-order-resume-third', 'entity-order-resume-complete',
        'entity-order-delete-first', 'entity-order-delete-complete', 'schema-scalar-new-first', 'schema-scalar-new-second', 'schema-scalar-new-third', 'schema-scalar-new-complete',
        'schema-entity-new-first', 'schema-entity-new-second', 'schema-entity-new-third', 'schema-entity-new-fourth', 'schema-entity-new-complete',
        'schema-entity-upgrade-first', 'schema-entity-upgrade-complete'].includes(phase)) throw new Error('Ongeldige scalarfase');
      scalarBarrier = { phase, nonce: 'scalar-' + randomUUID() };
      const proof = await rpc('scalarArm', scalarBarrier);
      if (proof.nonce !== scalarBarrier.nonce || proof.phase !== scalarBarrier.phase) throw new Error('Ongebonden barrière');
      scalarArmed = true; return proof;
    }, close, crash: async () => {
    if (scalarBarrier && !scalarArmed) throw new Error('Native crashfase is nog niet bereikt');
    if (crashRequested || closing) throw new Error('Eigen browser wordt al beëindigd'); crashRequested = true;
    owner = await ownership(); process.kill(-owner.pgid, 'SIGKILL'); killIssued = true;
    await until(() => exit && disconnected && (!scalarBarrier || barrierClosed), 'SIGKILL, disconnect en barrièreafloop');
    if (exit.code !== null || exit.signal !== 'SIGKILL') throw new Error('Geen echte SIGKILL beëindiging');
    return proof();
  } };
  try {
    const opened = await rpc('open', { engine, profile, origin }); browserVersion = opened.browserVersion;
    await until(() => launches === 1 && launchPid, 'eigen launch-PID'); await ownership(); return owned;
  } catch (error) { await close().catch(() => {}); throw error; }
}
module.exports = { openOwned };
