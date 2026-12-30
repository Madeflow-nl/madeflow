// Begrensde proefdecimalen: precisie 28, HALF_EVEN per rekenbewerking.
(() => {
  const PRECISION = 28, MAX_EXPONENT = 256;
  const HALF_EVEN = 'HALF_EVEN', HALF_UP = 'HALF_UP';
  class DecimalError extends Error {
    constructor(code) { super(`Decimal: ${code}`); this.name = 'DecimalError'; this.code = code; }
  }
  const fail = code => { throw new DecimalError(code); };
  const abs = value => value < 0n ? -value : value;
  const digits = value => abs(value).toString().length;
  function power(value) {
    if (!Number.isSafeInteger(value) || value < 0 || value > 1024) fail('RANGE');
    return 10n ** BigInt(value);
  }
  function checkScale(scale, allowNegative = true) {
    if (!Number.isSafeInteger(scale) || Math.abs(scale) > MAX_EXPONENT || (!allowNegative && scale < 0)) fail('RANGE');
  }
  function checkMode(mode) {
    if (mode !== HALF_EVEN && mode !== HALF_UP) fail('ROUNDING_MODE');
  }
  function roundInteger(numerator, denominator, mode) {
    checkMode(mode);
    if (denominator <= 0n) fail('INVALID_OPERATION');
    const magnitude = abs(numerator);
    let quotient = magnitude / denominator;
    const twiceRemainder = 2n * (magnitude % denominator);
    if (twiceRemainder > denominator || (twiceRemainder === denominator
      && (mode === HALF_UP || quotient % 2n !== 0n))) quotient++;
    return numerator < 0n ? -quotient : quotient;
  }
  function finish(coefficient, exponent) {
    if (coefficient === 0n) return new DecimalValue(0n, 0);
    const excess = digits(coefficient) - PRECISION;
    if (excess > 0) {
      coefficient = roundInteger(coefficient, power(excess), HALF_EVEN);
      exponent += excess;
      if (digits(coefficient) > PRECISION) { coefficient /= 10n; exponent++; }
    }
    return new DecimalValue(coefficient, exponent);
  }

  class DecimalValue {
    constructor(coefficient, exponent) {
      if (typeof coefficient !== 'bigint' || !Number.isSafeInteger(exponent)) fail('RANGE');
      // Extra nullen uit delen/vermenigvuldigen mogen een geldige grenswaarde niet weigeren.
      while (coefficient !== 0n && exponent < -MAX_EXPONENT && coefficient % 10n === 0n) {
        coefficient /= 10n; exponent++;
      }
      if (digits(coefficient) > 128 || Math.abs(exponent) > MAX_EXPONENT) fail('RANGE');
      this.c = coefficient;
      this.e = exponent;
      Object.freeze(this);
    }
    add(value) {
      const other = D(value), exponent = Math.min(this.e, other.e);
      return finish(this.c * power(this.e - exponent) + other.c * power(other.e - exponent), exponent);
    }
    sub(value) {
      const other = D(value);
      return this.add(new DecimalValue(-other.c, other.e));
    }
    mul(value) {
      const other = D(value);
      return finish(this.c * other.c, this.e + other.e);
    }
    div(value) {
      const other = D(value);
      if (other.c === 0n) fail(this.c === 0n ? 'INVALID_OPERATION' : 'DIVISION_BY_ZERO');
      if (this.c === 0n) return new DecimalValue(0n, 0);
      const numerator = abs(this.c), denominator = abs(other.c);
      let order = digits(numerator) - digits(denominator);
      if (order >= 0 ? numerator < denominator * power(order) : numerator * power(-order) < denominator) order--;
      const shift = PRECISION - 1 - order;
      let coefficient = roundInteger(numerator * power(Math.max(shift, 0)), denominator * power(Math.max(-shift, 0)), HALF_EVEN);
      if ((this.c < 0n) !== (other.c < 0n)) coefficient = -coefficient;
      return finish(coefficient, this.e - other.e + order - PRECISION + 1);
    }
    cmp(value) {
      const other = D(value), exponent = Math.min(this.e, other.e);
      const left = this.c * power(this.e - exponent), right = other.c * power(other.e - exponent);
      return left < right ? -1 : left > right ? 1 : 0;
    }
    quantize(scale, mode = HALF_EVEN) {
      checkScale(scale);
      checkMode(mode);
      const exponent = -scale, shift = this.e - exponent;
      const coefficient = shift >= 0 ? this.c * power(shift) : roundInteger(this.c, power(-shift), mode);
      if (digits(coefficient) > PRECISION) fail('INVALID_OPERATION');
      return new DecimalValue(coefficient, exponent);
    }
    toFixed(scale) {
      checkScale(scale, false);
      const shift = this.e + scale;
      let coefficient = this.c;
      if (shift >= 0) coefficient *= power(shift);
      else {
        const divisor = power(-shift);
        if (coefficient % divisor !== 0n) fail('INEXACT_FORMAT');
        coefficient /= divisor;
      }
      const text = abs(coefficient).toString().padStart(scale + 1, '0'), sign = coefficient < 0n ? '-' : '';
      return sign + (scale === 0 ? text : `${text.slice(0, -scale)}.${text.slice(-scale)}`);
    }
    toString() {
      if (this.c === 0n) return '0';
      let text = abs(this.c).toString(), exponent = this.e;
      while (text.endsWith('0')) { text = text.slice(0, -1); exponent++; }
      const sign = this.c < 0n ? '-' : '', point = text.length + exponent;
      if (exponent >= 0) return sign + text + '0'.repeat(exponent);
      return sign + (point > 0 ? `${text.slice(0, point)}.${text.slice(point)}` : `0.${'0'.repeat(-point)}${text}`);
    }
  }

  function D(value) {
    if (value instanceof DecimalValue) return value;
    if (typeof value !== 'string' || value.length > 256) fail('INPUT');
    const match = /^([+-]?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(value);
    if (!match) fail('INPUT');
    const fraction = match[3] || '', coefficient = (match[2] + fraction).replace(/^0+/, '') || '0';
    const writtenExponent = Number(match[4] || '0');
    if (coefficient.length > 128 || !Number.isSafeInteger(writtenExponent) || Math.abs(writtenExponent) > MAX_EXPONENT) fail('RANGE');
    return new DecimalValue((match[1] === '-' ? -1n : 1n) * BigInt(coefficient), writtenExponent - fraction.length);
  }
  globalThis.ProofDecimal = Object.freeze({ D, DecimalError, PRECISION, HALF_EVEN, HALF_UP });
})();
