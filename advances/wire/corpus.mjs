// Standalone reference for the subset in RESEARCH.md. No OCaml output as input.
export const DEFAULT_SEED = 0x51c0ffee;
export const lengths = [0, 1, 2, 3, 7, 15, 31, 126, 127, 128, 129, 256, 65534, 65535, 65536, 65537];
const numbers = [0, -129, 1, -128, -1, 127, 128, -32769, -32768, 32767, 32768,
  -2147483648, 2147483647, 255, -256, 65536];

export function nat0(n) {
  if (!Number.isInteger(n) || n < 0 || n > 0xffffffff) throw new RangeError("Nat0 outside subset");
  if (n < 128) return Buffer.from([n]);
  const out = Buffer.alloc(n < 65536 ? 3 : 5);
  out[0] = n < 65536 ? 0xfe : 0xfd;
  out.writeUIntLE(n, 1, out.length - 1);
  return out;
}

export function signed(n) {
  if (!Number.isInteger(n) || (n | 0) !== n) throw new RangeError("int outside subset");
  if (n >= 0 && n < 128) return Buffer.from([n]);
  if (n >= -128 && n < 0) return Buffer.from([0xff, n & 255]);
  const short = n >= -32768 && n < 32768;
  const out = Buffer.alloc(short ? 3 : 5);
  out[0] = short ? 0xfe : 0xfd;
  out.writeIntLE(n, 1, out.length - 1);
  return out;
}

const block = bytes => Buffer.concat([nat0(bytes.length), bytes]);
const hex = bytes => bytes.toString("hex");

export function encode(kind, value) {
  if (kind === "bytes" || kind === "string") return block(value);
  if (kind !== "nested") throw new Error("unknown schema");
  const { number, items, tail } = value;
  const parts = [signed(number), nat0(items.length)];
  for (const item of items) {
    parts.push(Buffer.from([item === null ? 0 : 1]));
    if (item !== null) parts.push(block(item));
  }
  return Buffer.concat([...parts, block(tail)]);
}

export function render(kind, value) {
  if (kind !== "nested") return hex(value);
  const options = value.items.map(item => item === null ? "-" : "+" + hex(item));
  return [value.number, options.join(","), hex(value.tail)].join(":");
}

export function corpus(seed = DEFAULT_SEED) {
  if (!Number.isInteger(seed) || seed <= 0 || seed > 0xffffffff)
    throw new RangeError("expected a nonzero uint32 seed");
  // xorshift32. Generate once outside both targets, including all random offsets.
  let state = seed;
  function next() {
    state ^= state << 13;
    state ^= state >>> 17;
    state ^= state << 5;
    return state >>> 0;
  }
  function binary(n) {
    const data = Buffer.alloc(n);
    for (let i = 0; i < n; i++) data[i] = next() >>> 24;
    return data;
  }

  const cases = [];
  for (let i = 0; i < 128; i++) {
    const length = lengths[i] ?? (4 + next() % 1021);
    let data = binary(length);
    if (i === 1) data = Buffer.of(0);
    if (i === 2) data = Buffer.of(0, 255);
    if (i === 3) data = Buffer.of(65, 0, 255);
    if (length === 256) data = Buffer.from(Array.from({ length }, (_, j) => j));
    const [start, suffix, fill] = i < 2 ? [0, 0, 255] : i === 3 ? [1, 1, 46]
      : [next() % 64, 1 + next() % 31, next() & 255];
    const number = numbers[i] ?? (next() | 0);
    const tail = i === 1 ? Buffer.of(90) : binary(next() % 17);
    let items = [null, data, Buffer.alloc(0)];
    if (i === 0) items = [];
    if (i === 2) items = [null, Buffer.alloc(0)];
    if (i === 8 || i === 9) items = [...Array(length - 1).fill(null), data];
    if (i >= lengths.length) {
      items = Array.from({ length: next() % 8 }, () => next() & 1 ? null : binary(next() % 65));
      items.splice(next() % (items.length + 1), 0, data);
    }
    for (const kind of ["bytes", "string", "nested"]) {
      const value = kind === "nested" ? { number, items, tail } : data;
      const key = kind + "-" + String(i).padStart(3, "0");
      // Complementary fills reveal skipped writes even if one fill equals the value.
      for (const [side, byte] of [["a", fill], ["b", fill ^ 255]]) {
        cases.push({ id: key + "-" + side, kind, start, suffix, fill: byte, value });
      }
    }
  }
  return cases;
}
