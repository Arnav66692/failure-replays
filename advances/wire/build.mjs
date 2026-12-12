import { execFileSync } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { sha256 } from "./check.mjs";

const home = fileURLToPath(new URL(".", import.meta.url));
export const release = "2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525";
export const development = "13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa";
const read = path => readFileSync(path, "utf8");
const run = (file, args, options = {}) => execFileSync(file, args, {
  stdio: ["pipe", "pipe", "inherit"], maxBuffer: 16 << 20, ...options,
});

export function toolchain() {
  const version = (program, flag = "--version") => run(program, [flag]).toString().trim();
  return { platform: process.platform + "-" + process.arch, ocamlopt: version("ocamlopt", "-version"),
    dune: version("dune"), jsOfOcaml: version("js_of_ocaml"), node: process.version };
}

// Apply the prior two substitutions only inside the bytes stub. The release
// and development versions use different whitespace in the function body.
export function repair(source) {
  const marker = "//Provides: bin_prot_blit_bytes_buf_stub\n";
  const [prefix, rest, extra] = source.split(marker);
  if (!rest || extra !== undefined) throw new Error("expected one bytes stub");
  const end = rest.indexOf("\n}");
  const stub = rest.slice(0, end);
  const old = "caml_bigstring_blit_string_to_ba";
  if (end < 0 || stub.split(old).length !== 3 || !stub.startsWith("//Requires: " + old + "\n")
      || !stub.includes("return " + old + "(")) throw new Error("unexpected bytes stub");
  return prefix + marker + stub.replaceAll(old, "caml_bigstring_blit_bytes_to_ba") + rest.slice(end);
}

export function measure(repo, runtime, input, record) {
  const cwd = mkdtempSync(join(tmpdir(), "wire-check-"));
  const git = (...args) => run("git", ["--no-replace-objects", "-C", repo, ...args]);
  const path = name => join(cwd, name);
  try {
    if (repo) {
      const archive = git("archive", "--format=tar", release, "src", "shape", "bin_prot.opam", "dune", "dune-project");
      run("tar", ["-xf", "-"], { cwd, input: archive });
    } else {
      writeFileSync(path("dune-project"), "(lang dune 3.11)\n");
    }
    cpSync(join(home, "probe"), path("probe"), { recursive: true });
    writeFileSync(path("input.tsv"), input);

    function execute(name, source) {
      if (source !== undefined) writeFileSync(path("src/runtime.js"), source);
      const probe = "probe/wire_probe";
      run("dune", ["build", "--root", ".", "--profile", "release", probe + ".exe", probe + ".bc.js"], { cwd });
      const exe = "_build/default/" + probe;
      const native = name + ".native.tsv", js = name + ".js.tsv";
      run("./" + exe + ".exe", ["input.tsv", native], { cwd });
      run(process.execPath, [exe + ".bc.js", "input.tsv", js], { cwd });
      const replay = data => {
        writeFileSync(path("from-js.tsv"), data);
        const output = name + ".replay.tsv";
        run("./" + exe + ".exe", ["from-js.tsv", output], { cwd });
        return read(path(output));
      };
      record(name, source === undefined ? null : sha256(source), read(path(native)), read(path(js)), replay);
    }

    if (!repo) return execute("installed");
    if (runtime) return execute("candidate", read(runtime));
    const original = read(path("src/runtime.js"));
    const dev = git("cat-file", "blob", development + ":src/runtime.js").toString();
    for (const [name, source] of [["release", original], ["development-runtime", dev]]) {
      execute(name + "-original", source);
      execute(name + "-repaired", repair(source));
    }
  } finally {
    rmSync(cwd, { recursive: true, force: true });
  }
}
