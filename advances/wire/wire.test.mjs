import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { repair } from "./build.mjs";
import { compare, crossInput, crossRead, input, inspect, prediction, sha256 } from "./check.mjs";
import { corpus, encode, lengths, nat0, signed } from "./corpus.mjs";

const all = corpus();
const pair = key => all.filter(c => c.id.startsWith(key + "-"));
const minimal = pair("bytes-001");
const correct = minimal.map(c => prediction(c)).join("");
const stale = minimal.map(c => prediction(c, true)).join("");

test("literal vectors distinguish unsigned lengths from signed integers", () => {
  for (const [n, expected] of [[0, "00"], [127, "7f"], [128, "fe8000"], [32768, "fe0080"],
    [65535, "feffff"], [65536, "fd00000100"]]) assert.equal(nat0(n).toString("hex"), expected);
  for (const [n, expected] of [[-2147483648, "fd00000080"], [-32769, "fdff7fffff"],
    [-32768, "fe0080"], [-129, "fe7fff"], [-128, "ff80"], [-1, "ffff"], [0, "00"],
    [127, "7f"], [128, "fe8000"], [32767, "feff7f"], [32768, "fd00800000"],
    [2147483647, "fdffffff7f"]]) assert.equal(signed(n).toString("hex"), expected);
  assert.throws(() => nat0(-1), RangeError);
  assert.throws(() => signed(2147483648), RangeError);
});

test("literal composite includes None, Some zero byte, Some empty and tail Z", () => {
  const value = { number: -129, items: [null, Buffer.of(0), Buffer.alloc(0)], tail: Buffer.of(90) };
  assert.equal(encode("nested", value).toString("hex"), "fe7fff03000101000100015a");
  assert.equal(encode("bytes", Buffer.of(65, 0, 255)).toString("hex"), "034100ff");
});

test("fixed corpus fingerprint, seed variation, list boundaries, paired guards", () => {
  assert.equal(sha256(input(all)), "9f8d0c39c2261462eb8fae2f97af808542f00bd12004e6dad85585cea6cc3ce1");
  assert.notEqual(sha256(input(all)), sha256(input(corpus(42))));
  assert.throws(() => corpus(0), RangeError);
  assert.equal(new Set(all.map(c => c.id)).size, 768);
  assert.deepEqual(all.filter(c => c.kind === "bytes" && c.id.endsWith("a"))
    .slice(0, lengths.length).map(c => c.value.length), lengths);
  assert.equal(new Set(pair("bytes-011")[0].value).size, 256);
  assert.equal(pair("nested-008")[0].value.items.length, 127);
  assert.equal(pair("nested-009")[0].value.items.length, 128);
  for (let i = 0; i < all.length; i += 2) {
    const [a, b] = [all[i], all[i + 1]];
    assert.deepEqual(b, { ...a, id: a.id.slice(0, -1) + "b", fill: a.fill ^ 255 });
  }
});

test("the original model fails one fill and is masked by the other", () => {
  const { js, different } = compare(minimal, correct, stale, { baseline: true });
  assert.equal(different, 1);
  assert.equal(js.summary.fillSensitivePairs, 1);
  assert.deepEqual(js.summary.errors, { destination: 1, decoded: 1 });
  assert.throws(() => compare(minimal, correct, correct, { baseline: true }), /unexpected baseline/);
  assert.throws(() => compare(minimal, correct, stale), /JS bytes-001-a: wire at buffer byte 1/);
});

test("shared wrong wire is rejected even when backends and decoded values agree", () => {
  const shared = correct.replace("0100", "0101");
  assert.throws(() => compare(minimal, shared, shared), /native bytes-001-a: wire at buffer byte 1/);
});

test("both guards, size, cursors, source, independent read and truncation are mandatory", () => {
  const cases = pair("bytes-003");
  const second = prediction(cases[1]);
  for (const [column, wrong, reason] of [
    [1, "5", /size/], [2, "4", /writeStop/], [3, "ff034100ff2e", /prefix guard/],
    [3, "2e034100ffff", /suffix guard/], [4, "4", /readStop/], [5, "00", /decoded/],
    [6, "00", /source/], [7, "4", /referenceStop/], [8, "00", /referenceDecoded/],
    [9, "accepted", /truncation/],
  ]) {
    const fields = prediction(cases[0]).trimEnd().split("\t");
    fields[column] = wrong;
    assert.throws(() => inspect(cases, fields.join("\t") + "\n" + second), reason);
  }
});

test("empty, duplicated, reordered or incomplete records cannot pass", () => {
  const [a, b] = minimal.map(c => prediction(c));
  for (const text of ["", a, a + a, b + a, a + b + b, (a + b).trimEnd(), a.replace("\t", "") + b])
    assert.throws(() => inspect(minimal, text), /row/);
});

test("native replay consumes actual JS bytes and rejects a fabricated recovery", () => {
  const guarded = pair("bytes-003");
  const output = guarded.map(c => prediction(c, true)).join("");
  assert.equal(crossInput(guarded, output).split("\n")[0], "bytes-003-a\tbytes\t1\t1\t46\t4100ff\t032e2e2e");
  const { native, js } = compare(minimal, correct, stale, { baseline: true });
  assert.throws(() => crossRead(minimal, native, js, correct), /native replay disagrees/);
  const replay = correct.replace("00\tshort", "ff\tshort");
  assert.equal(crossRead(minimal, native, js, replay).summary.changed, 1);
});

test("repair stays within the bytes stub and rejects an unexpected source", () => {
  const old = "caml_bigstring_blit_string_to_ba";
  const stub = name => "//Provides: bin_prot_blit_" + name + "_buf_stub\n//Requires: " +
    old + "\nfunction f() {\n  return " + old + "();\n}\n";
  const original = stub("string") + stub("bytes") + stub("other");
  const fixed = repair(original);
  assert.equal(fixed, stub("string") + stub("bytes").replaceAll(old, "caml_bigstring_blit_bytes_to_ba") + stub("other"));
  for (const src of [fixed, "", original + original]) assert.throws(() => repair(src), /stub/);
});

test("offline audit checks the recorded experiment", () => {
  const stdout = execFileSync(process.execPath, ["run.mjs", "--audit"],
    { cwd: new URL(".", import.meta.url), encoding: "utf8" });
  assert.match(stdout, /JS failed 504/);
  assert.match(stdout, /JS passed 768/);
});
