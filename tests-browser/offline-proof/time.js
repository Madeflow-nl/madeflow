// UTC-microseconden en getoetste Amsterdamse kalendergrenzen; geen ORM- of boekingsbeleid.
(() => {
  const zone = 'Europe/Amsterdam', hour = 3600000; let formatter;
  class TimeInputError extends Error {
    constructor() { super('Ongeldige of niet ondersteunde tijdinvoer'); this.name = 'TimeInputError'; }
  }
  const require = value => { if (!value) throw new TimeInputError(); };
  const shape = (value, keys) => value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === keys.length && keys.every(key => Object.hasOwn(value, key));
  const micros = value => { require(typeof value === 'string' && /^(0|-?[1-9]\d{0,19})$/.test(value)); return BigInt(value); };
  const millis = value => Number(value / 1000n - (value < 0n && value % 1000n !== 0n ? 1n : 0n));
  function parts(ms) {
    require(Number.isSafeInteger(ms)); const date = new Date(ms), year = date.getUTCFullYear();
    require(year >= 999 && year <= 9999);
    if (!formatter) {
      const candidate = new Intl.DateTimeFormat('en-GB', { timeZone: zone, calendar: 'gregory', numberingSystem: 'latn',
        year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' });
      const options = candidate.resolvedOptions();
      require(options.timeZone === zone && options.calendar === 'gregory' && options.numberingSystem === 'latn' && options.hourCycle === 'h23');
      formatter = candidate;
    }
    const fields = Object.fromEntries(formatter.formatToParts(ms).filter(part => part.type !== 'literal').map(part => [part.type, part.value]));
    require(['year', 'month', 'day', 'hour', 'minute', 'second'].every(key => /^\d+$/.test(fields[key])) && Number(fields.hour) < 24);
    return { day: `${fields.year.padStart(4, '0')}-${fields.month}-${fields.day}`, clock: `${fields.hour}:${fields.minute}:${fields.second}` };
  }
  function dateMillis(day) {
    require(typeof day === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(day));
    const ms = Date.parse(day + 'T00:00:00.000Z');
    require(Number.isFinite(ms) && Number(day.slice(0, 4)) >= 1000 && Number(day.slice(0, 4)) <= 9998
      && new Date(ms).toISOString().slice(0, 10) === day);
    return ms;
  }
  function midnight(day, nominal) {
    let low = nominal - 36 * hour, high = nominal + 36 * hour;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (parts(middle).day < day) low = middle + 1; else high = middle;
    }
    require(parts(low).day === day && parts(low - 1).day < day);
    return BigInt(low) * 1000n;
  }
  function label(instant) {
    const ms = millis(instant), local = parts(ms), localMs = Date.parse(`${local.day}T${local.clock}.000Z`);
    require(Number.isSafeInteger(localMs));
    const fraction = ((instant % 1000000n + 1000000n) % 1000000n).toString().padStart(6, '0');
    return { instant: instant.toString(), day: local.day, clock: local.clock + '.' + fraction,
      offset_seconds: (localMs - Math.floor(ms / 1000) * 1000) / 1000 };
  }
  function calculate(suppliedInput) {
    try {
      const input = structuredClone(suppliedInput); require(input && ['day', 'window'].includes(input.op));
      require(shape(input, input.op === 'day' ? ['op', 'day', 'zone', 'instants'] : ['op', 'from', 'until', 'instants']));
      require(Array.isArray(input.instants) && input.instants.length <= 64 && Object.keys(input.instants).length === input.instants.length);
      const values = Array.from(input.instants, micros);
      if (input.op === 'window') {
        const from = input.from === null ? null : micros(input.from), until = micros(input.until);
        return { inside: values.map(value => (from === null || value > from) && value <= until) };
      }
      require(input.zone === zone); const nominal = dateMillis(input.day), nextNominal = nominal + 24 * hour;
      const nextDay = new Date(nextNominal).toISOString().slice(0, 10);
      const start = midnight(input.day, nominal), end = midnight(nextDay, nextNominal);
      return { start: start.toString(), end: end.toString(), duration_us: (end - start).toString(),
        inside: values.map(value => start <= value && value < end), labels: values.map(label) };
    } catch { throw new TimeInputError(); }
  }
  globalThis.TimeProof = Object.freeze({ calculate });
})();
