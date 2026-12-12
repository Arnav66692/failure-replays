import { createHash } from "node:crypto";
import { encode, render } from "./corpus.mjs";

export const sha256 = data => createHash("sha256").update(data).digest("hex");
const hex = bytes => bytes.toString("hex");
const columns = ["id", "size", "writeStop", "destination", "readStop", "decoded",
  "source", "referenceStop", "referenceDecoded", "truncation"];
const tsv = fields => fields.join("\t") + "\n";

export function input(cases) {
  return cases.map(({ id, kind, start, suffix, fill, value }) => tsv([
    id, kind, start, suffix, fill, render(kind, value), hex(encode(kind, value)),
  ])).join("");
}

// Falsifiable prediction for the original JS builds only. Keep it separate
// from the reference encoder and the calculation of the actual pass rate.
function staleValue({ kind, value, fill }) {
  const stale = bytes => bytes === null ? null : Buffer.alloc(bytes.length, fill);
  if (kind === "bytes") return stale(value);
  if (kind === "nested") return { ...value, items: value.items.map(stale) };
  return value;
}

export function prediction(c, stale = false) {
  const { id, start, suffix, fill, kind, value } = c;
  const source = render(kind, value);
  const written = stale ? staleValue(c) : value;
  const wire = encode(kind, written);
  const stop = start + wire.length;
  const dst = Buffer.alloc(stop + suffix, fill);
  wire.copy(dst, start);
  return tsv([id, wire.length, stop, hex(dst), stop, render(kind, written),
    source, stop, source, "short"]);
}

function parse(cases, text) {
  const lines = text.split("\n");
  if (lines.pop() !== "" || lines.length !== cases.length || !cases.length)
    throw new Error("missing, extra or incomplete rows");
  return lines.map((line, index) => {
    const fields = line.split("\t");
    const id = cases[index].id;
    if (fields[0] !== id || fields.length !== columns.length)
      throw new Error(id + ": malformed or out-of-order row");
    return Object.fromEntries(columns.map((name, i) => [name, fields[i]]));
  });
}

function mismatch(c, actual, expected) {
  for (const name of columns) {
    const x = actual[name], y = expected[name];
    if (x === y) continue;
    if (name === "destination") {
      let i = 0;
      while (x.slice(i, i + 2) === y.slice(i, i + 2)) i += 2;
      const region = i / 2 < c.start ? "prefix guard" :
        i / 2 >= Number(expected.writeStop) ? "suffix guard" : "wire";
      return region + " at buffer byte " + i / 2 + " expected " +
        (y.slice(i, i + 2) || "EOF") + ", got " + (x.slice(i, i + 2) || "EOF");
    }
    return name + " expected " + y.slice(0, 48) + ", got " + x.slice(0, 48);
  }
}

// All verdicts use the correct format, including on intentionally broken builds.
export function inspect(cases, text, { baseline = false } = {}) {
  const rows = parse(cases, text);
  const oracle = parse(cases, cases.map(c => prediction(c)).join(""));
  const target = baseline ? parse(cases, cases.map(c => prediction(c, true)).join("")) : oracle;
  const byKind = {};
  const errors = {};
  let failed = 0, fillSensitivePairs = 0;
  for (const [i, c] of cases.entries()) {
    const counts = byKind[c.kind] ??= { cases: 0, failed: 0 };
    counts.cases++;
    const bad = columns.filter(name => rows[i][name] !== oracle[i][name]);
    if (bad.length) {
      failed++;
      counts.failed++;
      for (const name of bad) errors[name] = (errors[name] ?? 0) + 1;
    }
    const problem = mismatch(c, rows[i], target[i]);
    if (problem) throw new Error(c.id + (baseline ? " unexpected baseline: " : ": ") + problem);
    if (i % 2) {
      const body = row => row.destination.slice(2 * c.start, 2 * Number(row.writeStop));
      if (body(rows[i - 1]) !== body(rows[i])) fillSensitivePairs++;
    }
  }
  return {
    rows,
    summary: { sha256: sha256(text), passed: cases.length - failed, failed, byKind, errors, fillSensitivePairs },
  };
}

export function compare(cases, nativeText, jsText, options) {
  function checkBackend(name, text, mode) {
    try { return inspect(cases, text, mode); }
    catch (error) { throw new Error(name + " " + error.message); }
  }
  const native = checkBackend("native", nativeText);
  const js = checkBackend("JS", jsText, options);
  const different = native.rows.filter((row, i) => columns.some(k => row[k] !== js.rows[i][k])).length;
  if (different !== js.summary.failed) throw new Error("differential count disagrees with reference");
  return { native, js, different };
}

// Replay the JS writer's actual wire on the native reader, with no readable
// suffix. The probe loads reference inputs byte by byte, bypassing its writer.
export function crossInput(cases, jsText) {
  const rows = parse(cases, jsText);
  return cases.map(({ id, kind, start, suffix, fill, value }, i) => {
    const { destination, writeStop } = rows[i];
    const wire = destination.slice(2 * start, 2 * Number(writeStop));
    return tsv([id, kind, start, suffix, fill, render(kind, value), wire]);
  }).join("");
}

export function crossRead(cases, native, js, replayText) {
  const replay = parse(cases, replayText);
  let changed = 0;
  for (const [i, row] of replay.entries()) {
    const original = native.rows[i], sent = js.rows[i];
    for (const name of columns) {
      // The only expected changes from the native run are the two fields
      // which report decoding the supplied (now JS-produced) wire.
      const expected = name === "referenceDecoded" ? sent.decoded :
        name === "referenceStop" ? sent.readStop : original[name];
      if (row[name] !== expected) throw new Error(row.id + ": native replay disagrees on " + name);
    }
    if (row.referenceDecoded !== original.source) changed++;
  }
  return { rows: replay, summary: { changed, sha256: sha256(replayText) } };
}
