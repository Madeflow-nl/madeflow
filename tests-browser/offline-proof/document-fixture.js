// Alleen deterministische synthetische documentbytes; geen cryptografische sleutelgenerator.
const { crc32, deflateSync } = require('node:zlib');

function png(size, seed = 20261104) {
  if (!Number.isSafeInteger(size) || size < 128 || size > 256 * 1024 * 1024
    || !Number.isSafeInteger(seed) || seed < 0 || seed > 0xffffffff) throw new Error('Ongeldige PNG-fixture');
  const chunk = (name, bytes) => {
    const type = Buffer.from(name);
    const head = Buffer.alloc(4), tail = Buffer.alloc(4);
    head.writeUInt32BE(bytes.length);
    tail.writeUInt32BE(crc32(Buffer.concat([type, bytes])));
    return Buffer.concat([head, type, bytes, tail]);
  };
  const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const dimensions = Buffer.alloc(13);
  dimensions.writeUInt32BE(1, 0);
  dimensions.writeUInt32BE(1, 4);
  dimensions[8] = 8;
  dimensions[9] = 6;
  const header = chunk('IHDR', dimensions), pixels = chunk('IDAT', deflateSync(Buffer.from([0, 51, 102, 153, 255])));
  const end = chunk('IEND', Buffer.alloc(0));
  const padding = Buffer.alloc(size - signature.length - header.length - pixels.length - end.length - 12);
  for (let i = 0; i < padding.length; i++) { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; padding[i] = seed >>> 24; }
  return Buffer.concat([signature, header, pixels, chunk('npAD', padding), end]);
}
module.exports = { png };
