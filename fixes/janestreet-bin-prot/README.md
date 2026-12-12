# Jane Street bin_prot · preserve bytes written from JavaScript

**Ready for contributor review** · [Complete patch including the regression test](bin-prot-with-test.patch) · [Compiled verification](compiled/README.md)

In a compiled write/read test, both versions returned position 5. Before the change the JavaScript reader returned three dots left in the destination. Afterward it returned the requested `A\000\255`. Native OCaml and the alternate JavaScript string mode passed in both runs.

The JavaScript stub returned success without copying the payload. Writing `[65, 0, 255]` at offset 1 into a buffer filled with 127 left `[127, 127, 127, 127, 127]`. The [two-line patch](bin-prot-js-bytes.patch) produced `[127, 65, 0, 255, 127]` in the same test.

## What failed

[The OCaml writer](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/write.ml#L167-L175) writes the length, calls [the bytes primitive](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/common.ml#L164-L172), and advances by the full length. [The JavaScript implementation](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/runtime.js#L47-L56) calls the string helper for both strings and bytes.

With [JavaScript strings enabled by default](https://github.com/ocsigen/js_of_ocaml/blob/6.5.0/compiler/lib/config.ml#L108), [string length](https://github.com/ocsigen/js_of_ocaml/blob/6.5.0/runtime/js/mlBytes.js#L849-L852) reads `.length`. [MlBytes](https://github.com/ocsigen/js_of_ocaml/blob/6.5.0/runtime/js/mlBytes.js#L550-L555) stores its length in `.l`. The string conversion [allocates a zero-length typed array](https://github.com/ocsigen/js_of_ocaml/blob/6.5.0/runtime/js/mlBytes.js#L616-L624) when given an undefined length. The destination retains its previous contents. A serialized message can therefore have a correct length and stale payload.

The patch changes the bytes stub's linker dependency and call to [the dedicated bytes helper](https://github.com/ocsigen/js_of_ocaml/blob/6.5.0/runtime/js/bigstring.js#L97-L114). The string stub stays intact.

## Measured result

[Node replay](replay.mjs) · [captured output](results.txt) · Node v26.13.0

Each row aggregates five cases across js_of_ocaml 5.9.1, 6.4.1, 6.5.0 and [ad17201](https://github.com/ocsigen/js_of_ocaml/commit/ad17201d3ee52404b616871a7842aea6218155bd). Counts are **failed cases**. Each runtime is tested in both modes.

| JavaScript strings | bin_prot [v0.17.0](https://github.com/janestreet/bin_prot/tree/v0.17.0) | [13a8eb4](https://github.com/janestreet/bin_prot/commit/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa) | 13a8eb4 with patch |
| --- | ---: | ---: | ---: |
| Enabled | 12/20 | 12/20 | 0/20 |
| Disabled | 0/20 | 0/20 | 0/20 |

All three nonempty bytes cases failed before the patch in the default mode. The cases include embedded zeroes, high bytes, both source and destination offsets, two internal byte representations, all 256 byte values, an empty copy, and a string control. The replay checks return values, source byte values and the entire destination including untouched sentinels.

## Reproduce

Run in this directory with Node and Git. The replay reads pinned Git blobs, applies the patch to a temporary copy and validates both the known failures and the fixed outputs. Neither clone is modified by the replay.

```sh
work=$(mktemp -d)
git clone --no-checkout --depth=1 https://github.com/janestreet/bin_prot.git "$work/bin_prot"
git -C "$work/bin_prot" fetch --depth=1 origin 13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa tag v0.17.0
git clone --no-checkout --depth=1 https://github.com/ocsigen/js_of_ocaml.git "$work/jsoo"
git -C "$work/jsoo" fetch --depth=1 origin ad17201d3ee52404b616871a7842aea6218155bd tag 5.9.1 tag 6.4.1 tag 6.5.0
node replay.mjs "$work/bin_prot" "$work/jsoo"
```

To inspect the applied diff on the pinned development revision, use the same temporary clone.

```sh
git -C "$work/bin_prot" checkout --detach 13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa
git -C "$work/bin_prot" apply --check "$PWD/bin-prot-js-bytes.patch"
git -C "$work/bin_prot" apply "$PWD/bin-prot-js-bytes.patch"
git -C "$work/bin_prot" diff --check
git -C "$work/bin_prot" diff
```

## Scope and remaining verification

The Node replay executes the real JavaScript stubs and selected runtime blocks. A [separate compiled check](compiled/results.txt) exercised native OCaml and js_of_ocaml 6.5.0 using the v0.17.0 library, including builds with the current development runtime before and after the repair. The new inline regression also ran in isolation on native and JS. The full development suite, including its [existing bytes serialization test](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/test/test_std.ml#L119-L132), and Wasm remain unverified.

[bin_prot.opam](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/bin_prot.opam) requires OCaml 5.1 or later and Dune 3.17 or later and lists no js_of_ocaml version constraint. The helper also exists in [4.1.0](https://github.com/ocsigen/js_of_ocaml/blob/4.1.0/runtime/bigstring.js#L88) and [5.4.0](https://github.com/ocsigen/js_of_ocaml/blob/5.4.0/runtime/bigstring.js#L88). Those two versions were inspected only. The patch targets 13a8eb4. The older bin_prot release was used solely to reproduce the bug.

No submission was made. Jane Street's [contribution instructions](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/CONTRIBUTING.md#L54-L70) require a real-name Developer Certificate of Origin sign-off from the contributor.
