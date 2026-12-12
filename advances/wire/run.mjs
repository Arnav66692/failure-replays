import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { measure, release, development, toolchain } from "./build.mjs";
import { DEFAULT_SEED, corpus, encode } from "./corpus.mjs";
import { compare, crossInput, crossRead, input, prediction, sha256 } from "./check.mjs";

const usage = `node run.mjs REPO [--runtime FILE] [--seed UINT32] [--pair bytes-001] [--json]
node run.mjs --installed [--seed UINT32] [--pair bytes-001] [--json]
node run.mjs --audit`;
// Pinned input files and their bytes-only repairs. Verify against the saved
// manifest offline and against actual source bytes during a live matrix run.
const runtimeHashes = {
  "release-original": "20717f9da32523122e516f88585f7ffd3942b7529c19b1d9d9486816d3c1181c",
  "release-repaired": "e789cc1f2ae0611c2ac9cb12ea1a941f0bc787373bbf453bf34295d0776daa40",
  "development-runtime-original": "ebb7a32bfede77a5d8c6652046b916dbe1b28c55e0f4e5989e7282580f68b184",
  "development-runtime-repaired": "17d90aca4d09502a3c674d797030040f3fda6adbe3457855c5aefe8d8c904040",
};
const stages = Object.keys(runtimeHashes);
const samples = new Set(["bytes-001-a", "bytes-001-b", "bytes-003-a", "string-001-a", "nested-001-a"]);

function summarize(cases, comparison, replayText) {
  const { native, js, different } = comparison;
  const replay = crossRead(cases, native, js, replayText);
  const traces = [];
  for (const [i, c] of cases.entries()) {
    if (cases.length !== 2 && !samples.has(c.id)) continue;
    traces.push({
      ...js.rows[i], start: c.start, suffix: c.suffix, fill: c.fill.toString(16).padStart(2, "0"),
      expectedWire: encode(c.kind, c.value).toString("hex"),
      nativeDestination: native.rows[i].destination, nativeDecodedJS: replay.rows[i].referenceDecoded,
    });
  }
  return { native: native.summary, js: js.summary, different, nativeReadingJS: replay.summary, traces };
}

function run(repo, options) {
  const seed = options.seed === undefined ? DEFAULT_SEED : Number(options.seed);
  let cases = corpus(seed);
  if (options.pair !== undefined) {
    cases = cases.filter(c => c.id.slice(0, -2) === options.pair);
    if (cases.length !== 2) throw new Error("unknown pair: " + options.pair);
  }
  const data = input(cases);
  const matrix = repo && !options.runtime;
  const result = {
    seed, cases: cases.length, inputSha256: sha256(data), toolchain: toolchain(),
    library: repo ? release : "installed", developmentRuntime: matrix ? development : null, builds: {},
  };
  measure(repo, options.runtime, data, (name, runtimeSha256, native, js, replay) => {
    try {
      if (matrix) assert.equal(runtimeSha256, runtimeHashes[name], "unexpected runtime SHA-256");
      const baseline = name.endsWith("-original");
      const comparison = compare(cases, native, js, { baseline });
      const summary = summarize(cases, comparison, replay(crossInput(cases, js)));
      result.builds[name] = { runtimeSha256, ...summary };
    } catch (error) {
      throw new Error(name + " " + error.message);
    }
  });
  if (matrix) {
    assert.deepEqual(Object.keys(result.builds), stages);
    if (!options.pair) assert(result.builds["release-original"].js.failed > 0, "missing reproduction");
  }
  return result;
}

// Offline consistency check only. Compute predictions from the format and
// prior failure model, then match recorded TSV digests, counts and samples.
function audit() {
  const saved = JSON.parse(readFileSync(new URL("results.json", import.meta.url), "utf8"));
  const cases = corpus(DEFAULT_SEED);
  assert.equal(saved.seed, DEFAULT_SEED);
  assert.equal(saved.cases, cases.length);
  assert.equal(saved.inputSha256, sha256(input(cases)));
  assert.equal(saved.library, release);
  assert.equal(saved.developmentRuntime, development);
  assert.deepEqual(Object.keys(saved.builds), stages);
  const good = cases.map(c => prediction(c));
  const stale = cases.map(c => prediction(c, true));
  const expectedReplay = good.map((line, i) => {
    const fields = line.split("\t");
    fields[8] = stale[i].split("\t")[5]; // Native decodes the stale payload seen by JS.
    return fields.join("\t");
  }).join("");
  for (const baseline of [false, true]) {
    const native = good.join("");
    const comparison = compare(cases, native, baseline ? stale.join("") : native, { baseline });
    const expected = summarize(cases, comparison, baseline ? expectedReplay : native);
    for (const name of stages.filter(n => n.endsWith("-original") === baseline)) {
      const { runtimeSha256, ...observed } = saved.builds[name];
      assert.equal(runtimeSha256, runtimeHashes[name]);
      assert.deepEqual(observed, expected, name + " differs from predicted records");
    }
  }
  return saved;
}

function display(result) {
  const { cases, builds } = result;
  const trace = builds["release-original"]?.traces.find(row => row.id === "bytes-001-a");
  if (trace) {
    const after = builds["release-repaired"].traces.find(row => row.id === trace.id);
    const masked = builds["release-original"].traces.find(row => row.id === "bytes-001-b");
    console.log(trace.id + "   input " + trace.source + ", fill " + trace.fill + ", offset " + trace.start);
    console.log("JS wire       " + trace.destination + " -> " + after.destination +
      "   native decoded " + trace.nativeDecodedJS + " -> " + after.nativeDecodedJS +
      "   write/read stops " + trace.writeStop + "/" + trace.readStop + " -> " + after.writeStop + "/" + after.readStop);
    console.log(masked.id + "   same input, fill " + masked.fill + "   original JS wire " + masked.destination + " (masked)");
  }
  const pairs = cases === 2 ? "1 pair" : cases / 2 + " pairs";
  console.log(cases + " executions per backend (" + pairs + "), seed " + result.seed);
  for (const [name, b] of Object.entries(builds)) {
    console.log(name.padEnd(30) + " native passed " + b.native.passed +
      "   JS passed " + b.js.passed + "   JS failed " + b.js.failed +
      "   changed on native read " + b.nativeReadingJS.changed);
  }
}

function main() {
  const { values, positionals } = parseArgs({ allowPositionals: true, options: {
    audit: { type: "boolean" }, installed: { type: "boolean" }, json: { type: "boolean" },
    seed: { type: "string" }, runtime: { type: "string" }, pair: { type: "string" },
  } });
  if (values.audit) {
    if (positionals.length || Object.keys(values).length !== 1) throw new Error(usage);
    const saved = audit();
    console.log("Saved results match expected stream hashes and sample rows (offline, no compilation).");
    display(saved);
    return;
  }
  if (positionals.length !== (values.installed ? 0 : 1) || values.runtime === "" ||
      (values.installed && values.runtime) || positionals[0] === "") throw new Error(usage);
  const result = run(positionals[0], values);
  if (values.json) console.log(JSON.stringify(result, null, 2));
  else display(result);
}

try { main(); } catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
