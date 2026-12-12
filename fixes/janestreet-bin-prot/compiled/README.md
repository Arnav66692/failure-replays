# Compiled byte serialization check

[Probe](repro.ml) · [Dune target](dune) · [Execution output](results.txt) · [Proposed patch with regression](../bin-prot-with-test.patch)

The short example in the initial reproduction was compiled and executed separately against the published opam package. The more extensive test in this directory checks the exact bytes, both returned positions, decoded payload, source offset, destination offset, adjacent sentinels and a string control.

| OCaml source | JS runtime | Native | Default JS | JS with use-js-string disabled |
|---|---|---|---|---|
| v0.17.0 | v0.17.0 | Pass | Fail | Pass |
| v0.17.0 | 13a8eb4 | Pass | Fail | Pass |
| v0.17.0 | 13a8eb4 with the two-line repair | Pass | Pass | Pass |
| v0.17.0 | v0.17.0 with the equivalent repair | Pass | Pass | Pass |

The native binary uses native stubs throughout. The released library source matches opam v0.17.0-1. Only the runtime file was substituted for the development comparison. The outputs in results.txt omit the deprecation warnings about `joo_global_object` in unrelated v0.17.0 float functions. The first four lines are versions of OCaml, js_of_ocaml, Dune and Node. The next two lines show the minimal issue reproduction.

## Repeat the development runtime comparison

Use a scratch OCaml 5.3.0 switch with Dune 3.25.0, bin_prot v0.17.0-1, js_of_ocaml-compiler 6.5.0 and Node on PATH. Run from this folder. The original default JS test should exit 1. The patched build should exit 0.

```sh
proof="$PWD"
work="$(mktemp -d)"
git clone https://github.com/janestreet/bin_prot.git "$work/bin_prot"
cd "$work/bin_prot"
git checkout --detach v0.17.0
mkdir probe
cp "$proof/repro.ml" "$proof/dune" probe/
git show 13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa:src/runtime.js > src/runtime.js
dune build --profile release probe/repro.exe probe/repro.bc.js
_build/default/probe/repro.exe
node _build/default/probe/repro.bc.js
git apply "$proof/../bin-prot-js-bytes.patch"
dune build --profile release probe/repro.exe probe/repro.bc.js
_build/default/probe/repro.exe
node _build/default/probe/repro.bc.js
```

For the alternate JS representation, add `(js_of_ocaml (flags (:standard --disable=use-js-string)))` to the executable stanza and rebuild each version. The older release has different whitespace, so its backport uses the same two helper substitutions within the bytes stub only.

## Isolated regression test

The new `blit_bytes_buf` expect test and the surrounding file’s Bigstring helper were extracted verbatim into a small Dune library using `base`, `base_bigstring`, `bin_prot`, `stdio` and `ppx_jane`. The native and JS test runners ran with `(inline_tests (modes native js) (flags -verbose))` and the **dev** profile. The failed JS expectation showed `......` with the original runtime. After the repair both modes matched `"..A\000\255."`. The test runner emitted a js_of_ocaml effects-backend warning. Verbose logs showed the test executed on each backend. Only the isolated regression was run. No full development branch or Wasm build was performed.
