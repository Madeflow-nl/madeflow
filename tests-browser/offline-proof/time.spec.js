const { readFileSync } = require('node:fs');
const { join, resolve } = require('node:path');
const { createHash } = require('node:crypto');
const { test, expect, prepare, closeProcess, SCOPE } = require('./harness');
const { runOracle } = require('./oracle');
let oracle;
test.use({ assets: { '/time.js': readFileSync(join(__dirname, 'time.js'), 'utf8') } });
test.beforeAll(() => {
  const pins = { 'kassa/services/kastelling_selectie.py': '2be45ec92bedf0a7d1af2139cfec174ebb8eb24931f4c989c5b960cc4b1fe74d',
    'orders/services/daily_revenue.py': 'a39b59155c79b3b26a6acd1b9dd41ac2b07268521f2684c40ddb5b4f7861a5c8' };
  for (const [path, hash] of Object.entries(pins)) expect(createHash('sha256').update(readFileSync(resolve(__dirname, '../..', path))).digest('hex')).toBe(hash);
  oracle = runOracle({ entry: 'tests/offline_proof/time_examples.py', schema: 'time-proof-v1' });
  expect(oracle.cases).toHaveLength(30); expect(oracle.timezone.sha256).toBe('a70f079e056dddb53942b473bbbd2a3a67faf5323292592096f554b5ef67b4aa');
  expect(oracle.timezone).toMatchObject({ name: 'Europe/Amsterdam', source: '/usr/share/zoneinfo/Europe/Amsterdam', parser: 'ZoneInfo.from_file' });
  console.info('TIMEZONE SOURCE', JSON.stringify(oracle.timezone));
});

test('kalenderdagen, DST en microsecondevensters rekenen koud offline gelijk aan de gepinde Python-tijdzone', async ({ harness: h }) => {
  const context = await h.open(); await prepare(context, h.url); await closeProcess(context); await h.stop();
  const page = await (await h.open('prepared', true)).newPage(); await page.goto(h.url + '/orders' + SCOPE);
  const actual = await page.evaluate(cases => cases.map(({ id, input }) => ({ id, ...TimeProof.calculate(input) })),
    oracle.cases.map(({ id, input }) => ({ id, input })));
  expect(actual).toEqual(oracle.cases.map(({ id, expected }) => ({ id, ...expected })));
  const result = id => actual.find(value => value.id === id);
  expect(result('day-2026-03-29').duration_us).toBe('82800000000');
  expect(result('day-2026-10-25').duration_us).toBe('90000000000');
  expect(result('day-2026-11-04').inside.slice(0, 6)).toEqual([false, true, true, true, false, false]);
  expect(result('day-as-cash-2026-11-04').inside.slice(0, 6)).toEqual([false, false, true, true, true, false]);
  expect(result('microseconds').inside).toEqual([false, false, true, true, false, false]);
  expect(result('adjacent').inside).toEqual([false, false, false, false, true, true]);
  const folds = result('day-2026-10-25').labels.slice(-2);
  expect(folds.map(value => value.clock)).toEqual(['02:30:00.000000', '02:30:00.000000']);
  expect(folds.map(value => value.offset_seconds)).toEqual([7200, 3600]); expect(folds[0].instant).not.toBe(folds[1].instant);
  expect(h.requests.some(request => request.includes('/orders'))).toBe(false);
});

test('tijdinvoer weigert ongeldige kalenderdatums, zones, units en verliesgevende getallen', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url), valid = oracle.cases.find(item => item.id === 'microseconds').input;
  const outcomes = await page.evaluate(valid => {
    const day = { op: 'day', day: '2026-11-04', zone: 'Europe/Amsterdam', instants: ['0'] };
    const sparse = new Array(1); sparse.note = 'geen tijdstip';
    const invalid = [{ ...valid, instants: sparse }, null, {}, { ...valid, unit: 'milliseconds' }, { ...valid, until: 1793793600000003 },
      ...['NaN', '1.2', '1e6', '+1', '01', '-0', ' 1', '1'.repeat(21)].map(until => ({ ...valid, until })),
      { ...valid, instants: [, '0'] }, { ...valid, instants: new Array(65).fill('0') },
      ...['2026-02-29', '2026-13-01', '2026-01-00', '26-01-01', '2026-1-1'].map(value => ({ ...day, day: value })),
      { ...day, zone: 'UTC' }, { ...day, instants: ['99999999999999999999'] }];
    return { rejected: invalid.map(input => { try { TimeProof.calculate(input); return false; } catch { return true; } }), result: TimeProof.calculate(valid) };
  }, valid);
  expect(outcomes.rejected).toHaveLength(22); expect(outcomes.rejected.every(Boolean)).toBe(true);
  expect(outcomes.result).toEqual(oracle.cases.find(item => item.id === 'microseconds').expected);
});

test('ontbrekende Intl-tijdzoneondersteuning geeft geen lokale-zonefallback', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  expect(await page.evaluate(() => {
    Intl.DateTimeFormat = function() { throw new RangeError('Geen tijdzone'); };
    try { TimeProof.calculate({ op: 'day', day: '2026-11-04', zone: 'Europe/Amsterdam', instants: [] }); return 'accepted'; }
    catch (error) { return error.name; }
  })).toBe('TimeInputError');
});

test('geweigerde afwijkende Intl-configuratie wordt nooit als bruikbare formatter onthouden', async ({ harness: h }) => {
  const page = await prepare(await h.open(), h.url);
  const result = await page.evaluate(() => {
    const Native = Intl.DateTimeFormat;
    Intl.DateTimeFormat = function(locale, options) { return new Native(locale, { ...options, timeZone: 'UTC' }); };
    return [0, 1].map(() => {
      try { TimeProof.calculate({ op: 'day', day: '2026-11-04', zone: 'Europe/Amsterdam', instants: [] }); return 'accepted'; }
      catch (error) { return error.name; }
    });
  });
  expect(result).toEqual(['TimeInputError', 'TimeInputError']);
});
