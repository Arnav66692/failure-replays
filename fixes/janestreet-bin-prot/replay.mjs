// Run from trusted Git clones. Read only pinned blobs, never their working trees.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

const [, , binProt, jsoo] = process.argv;
assert(binProt && jsoo, "usage: node replay.mjs <bin_prot clone> <js_of_ocaml clone>");
const base = "13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa";
const release = "2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525"; // v0.17.0
const runtimes = {
  "5.9.1": "a02342914f3221a298730d61537cc0d939ccb6e0",
  "6.4.1": "02ac3ba6a21f6f58b0a4c69b799ac6f43023d674",
  "6.5.0": "44b38d62dd8c215005ab6d4f6b860f2c6a5ab385",
  "ad17201": "ad17201d3ee52404b616871a7842aea6218155bd",
};

function blob(repo, sha, path) {
  return execFileSync("git", ["--no-replace-objects", "-C", repo, "cat-file", "blob", sha + ":" + path],
    { encoding: "utf8" });
}

function applyPatch(source) {
  const cwd = mkdtempSync(join(tmpdir(), "bin-prot-replay-"));
  try {
    const patch = fileURLToPath(new URL("./bin-prot-js-bytes.patch", import.meta.url));
    const file = join(cwd, "src/runtime.js");
    mkdirSync(join(cwd, "src"));
    writeFileSync(file, source);
    execFileSync("git", ["apply", "--check", patch], { cwd });
    execFileSync("git", ["apply", patch], { cwd });
    return readFileSync(file, "utf8");
  } finally {
    rmSync(cwd, { recursive: true, force: true });
  }
}

// Select the pinned runtime's actual //Provides blocks, including legacy prototypes.
// We exercise the valid-input path only. This is not a replacement for the jsoo linker.
function runtime(js, stubs, jsString) {
  const blocks = (js + "\n" + stubs).split(/(?=^\/\/Provides: )/m);
  function get(name) {
    const selected = blocks.filter(block =>
      block.split(/\s+/, 2)[1] === name &&
      !block.includes("//Version: < 4.11") &&
      !block.includes(jsString ? "//If: !js-string" : "//If: js-string"));
    assert.equal(selected.length, 1, "expected one definition of " + name);
    return selected[0];
  }
  const bytes = get("bin_prot_blit_bytes_buf_stub");
  const string = get("bin_prot_blit_string_buf_stub");
  for (const stub of [bytes, string]) {
    const dep = stub.match(/^\/\/Requires: (\w+)$/m)?.[1];
    assert(dep && stub.includes("return " + dep + "("), "incorrect linker dependency");
  }
  const src = [
    "MlBytes", "caml_ml_bytes_length", "caml_bytes_unsafe_get", "caml_bytes_of_jsbytes",
    "caml_convert_bytes_to_array", "caml_uint8_array_of_bytes", "caml_uint8_array_of_string",
    "caml_ml_string_length", "caml_string_unsafe_get", "caml_ba_custom_name",
    "Ml_Bigarray", "Ml_Bigarray_c_1_1", "caml_ba_get_size", "caml_ba_get_size_per_element",
    "caml_ba_create_unsafe", "caml_bigstring_blit_string_to_ba", "caml_bigstring_blit_bytes_to_ba",
  ].map(get).concat(bytes, string);
  return runInNewContext(src.join("\n") + '\n({ MlBytes, makeBytes: caml_bytes_of_jsbytes, ' +
    'makeBuffer: caml_ba_create_unsafe, read: caml_bytes_unsafe_get, ' +
    'bytes: bin_prot_blit_bytes_buf_stub, string: bin_prot_blit_string_buf_stub })');
}

const cases = [
  ["array", [65, 0, 255], 0, 1, 3],
  ["packed", [9, 255, 0, 128, 4], 1, 2, 3],
  ["array", Array.from({ length: 256 }, (_, i) => i), 0, 0, 256],
  ["packed", [], 0, 1, 0],
  ["string", [8, 65, 0, 255], 1, 1, 3],
];

function replay(api, jsString, fixed) {
  const failures = [];
  let example;
  for (const [i, [kind, input, pos, dst, len]] of cases.entries()) {
    const text = String.fromCharCode(...input);
    const source = kind === "array" ? new api.MlBytes(4, Uint8Array.from(input), input.length)
      : kind === "string" && jsString ? text : api.makeBytes(text);
    const data = new Uint8Array(dst + len + 1).fill(127);
    const buf = api.makeBuffer(12, 0, [data.length], data);
    const expected = data.slice();
    expected.set(input.slice(pos, pos + len), dst);
    const copy = kind === "string" ? api.string : api.bytes;
    assert.equal(copy(pos, source, dst, buf, len), 0);
    if (kind !== "string") {
      assert.deepEqual(input.map((_, index) => api.read(source, index)), input);
    }
    if (i === 0) example = [...data];
    if (!data.every((x, j) => x === expected[j])) failures.push(i);
  }
  assert.deepEqual(failures, jsString && !fixed ? [0, 1, 2] : []);
  return { example, failures: failures.length };
}

const original = blob(binProt, base, "src/runtime.js");
const patched = applyPatch(original);
const older = blob(binProt, release, "src/runtime.js");
for (const [version, commit] of Object.entries(runtimes)) {
  const js = ["mlBytes", "bigarray", "bigstring"]
    .map(name => blob(jsoo, commit, "runtime/js/" + name + ".js")).join("\n");
  for (const mode of [true, false]) {
    const baseline = replay(runtime(js, original, mode), mode, false);
    assert.deepEqual(replay(runtime(js, older, mode), mode, false), baseline);
    const corrected = replay(runtime(js, patched, mode), mode, true);
    console.log("jsoo", version, "js-string", mode, "| failures /", cases.length,
      "| v0.17.0 and base", baseline.failures, "| patched", corrected.failures,
      "|", JSON.stringify(baseline.example), "->", JSON.stringify(corrected.example));
  }
}
