# A successful write left the previous byte in the buffer

I sent one zero byte from JavaScript to native OCaml with Jane Street’s `bin_prot`. The receiver got `ff`. Both cursors stopped at byte 2, exactly where they should. Changing only the destination’s initial contents made the bug disappear.

| Input `00`, offset 0 | Wire bytes | Native read | Write / read end |
|---|---|---|---|
| Original, fill `ff` | `01 ff` | `ff` | 2 / 2 |
| Original, fill `00` | `01 00` | `00` | 2 / 2 |
| Repaired, either fill | `01 00` | `00` | 2 / 2 |

The first byte encodes the length. The default JS runtime used the string copy helper for mutable bytes. I switched the [helper and its dependency declaration](../../fixes/janestreet-bin-prot/bin-prot-js-bytes.patch) to the bytes variant and checked the result against a separate encoder.

[Traces and hashes](results.json) · [Format and attribution](RESEARCH.md) · [Protocol](PLAN.md) · [OCaml probe](probe/wire_probe.ml) · [Independent encoder](corpus.mjs)

## Check the saved run

From `advances/wire` with Node 22 or newer, run these commands. There are no npm dependencies.

```sh
node --test wire.test.mjs
node run.mjs --audit
```

The ten tests include corrupt guards, missing rows, wrong cursors and a case where both backends agree on the wrong payload. The offline audit checks the saved hashes, counts and sample traces against the predicted streams. It does not compile or execute OCaml.

## What changed

| Library and JS runtime | Native passed | JS failed | JS passed | Wrong values when native decoded JS output |
|---|---:|---:|---:|---:|
| v0.17.0, original | 768/768 | 504 | 264 | 504 |
| v0.17.0, repaired | 768/768 | 0 | 768 | 0 |
| v0.17.0 + 13a8eb4 runtime, original | 768/768 | 504 | 264 | 504 |
| v0.17.0 + 13a8eb4 runtime, repaired | 768/768 | 0 | 768 | 0 |

Each row uses the **same 384 inputs with two complementary fills**. In each original JS run, 253 of 256 bytes cases and 251 of 256 nested cases failed. All 256 string controls passed. The destination fill changed the encoded message in 253 pairs. Two cases happened to pass with one fill.

I checked sizes, cursor positions, source preservation, guards, round trips, reads of independently encoded input and rejection of a one-byte truncation. [The checker](check.mjs) also feeds the actual JS output to a native reader. In [the saved traces](results.json), compare `expectedWire` with `destination` and `nativeDecodedJS`. The `nested-001-a` trace isolates a changed byte between intact fields.

## Compile the real codecs

Use Git, tar, Node, a C toolchain and an initialized opam installation. Skip the switch setup if you already have these versions.

```sh
opam switch create wire-check 5.3.0
eval "$(opam env --switch=wire-check --set-switch)"
opam install dune.3.25.0 base.v0.17.3 bin_prot.v0.17.0-1 js_of_ocaml-compiler.6.5.0
repo="$(mktemp -d)/bin_prot"
git clone --no-checkout https://github.com/janestreet/bin_prot.git "$repo"
node run.mjs "$repo" --pair bytes-001
node run.mjs "$repo"
node run.mjs "$repo" --seed 42
```

[The build script](build.mjs) exports the pinned release from Git into a temporary directory. It compiles the same probe natively and with default js_of_ocaml settings. Only `src/runtime.js` changes between stages. All four runtime hashes must match. The original JS run must reproduce the precise stale-byte pattern and every corrected case must pass. The original release emits deprecation warnings about `joo_global_object` in unrelated float code.

I repeated the full run on Node 22.24.0 and 26.13.0 on macOS arm64. The results differed only in the recorded Node version. The [corpus](corpus.mjs) covers 57 starting offsets, embedded zeros, all 256 byte values, lengths through 65,537, 127/128 list counts and signed 32-bit limits. These deliberately selected cases give no estimate of production incidence.

## Test a candidate runtime

Strict mode exits 1 on the first difference. This control fails at `bytes-001-a`, buffer byte 1, with `ff` instead of `00`.

```sh
scratch="$(mktemp -d)"
mkdir "$scratch/src"
git -C "$repo" show 13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa:src/runtime.js > "$scratch/src/runtime.js"
node run.mjs "$repo" --runtime "$scratch/src/runtime.js" --pair bytes-001
```

Apply the small patch in the same scratch directory and rerun all cases.

```sh
patch -d "$scratch" -p1 < ../../fixes/janestreet-bin-prot/bin-prot-js-bytes.patch
node run.mjs "$repo" --runtime "$scratch/src/runtime.js"
```

Use `node run.mjs --installed` to check the installed package, or `--json` to inspect a run. Only pass runtime code you trust.

The [original investigation](../../fixes/janestreet-bin-prot/README.md) predates this suite. I used Codex for research, implementation, tests and review. [Jane Street’s contribution guide](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/CONTRIBUTING.md) requires real-name DCO sign-off. This test covers three schemas and one compiler setup. I did not test the full development library, browsers, Wasm, other compiler versions or throughput.
