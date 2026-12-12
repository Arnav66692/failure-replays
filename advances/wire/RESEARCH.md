# Why the receiver gets a different byte

**Pinned builds · December 11, 2026.** The original
default-JS writer left the old buffer contents in every tested bytes
payload. The independent decoder check succeeded on correctly prepared
records. When the native process consumed the *actual JS output*, it
returned a changed value in 504 of 768 executions. The bytes-helper
repair reduced that count to zero in each experiment.
[Run data](results.json) · [Predefined checks](PLAN.md)

**Attribution.** The [earlier investigation](../../fixes/janestreet-bin-prot/README.md),
[compiled example](../../fixes/janestreet-bin-prot/compiled/repro.ml) and
[repair](../../fixes/janestreet-bin-prot/bin-prot-js-bytes.patch) identified
the fault before this work. The additions here are the independent format
encoder, complementary-fill corpus, nested messages, separate reader tests,
JS-to-native replay and strict regression mode. The runner is self-contained.

## 1. Which bytes must agree across backends?

**Source evidence.** The [format specification](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/README.md#L132-L211)
uses little-endian integers and natural numbers for lengths. The string
section specifies raw contents following the length. For mutable bytes,
the [release writer](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/write.ml#L124-L176)
and [reader](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/read.ml#L232-L268)
confirm the same framing. This distinction matters when building a second
implementation from the prose.

| Value | Length (Nat0) | Signed int |
|---:|---|---|
| 127 | `7f` | `7f` |
| 128 | `fe 80 00` | `fe 80 00` |
| 32,768 | `fe 00 80` | `fd 00 80 00 00` |
| 65,535 | `fe ff ff` | `fd ff ff 00 00` |
| 65,536 | `fd 00 00 01 00` | `fd 00 00 01 00` |

[Option and tuple rules](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/README.md#L238-L251),
[list framing](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/README.md#L291-L294)
and the [release combinators](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/write.ml#L236-L266)
give a hand-checkable example. The tuple below contains a negative int,
a list with three options and a trailing string.

```text
value       -129      [ None   Some(00)   Some(empty) ]   "Z"
reference   fe 7f ff  03 00    01 01 00   01 00           01 5a
original JS fe 7f ff  03 00    01 01 ff   01 00           01 5a
                                     ^^
```

**Observed.** In `nested-001-a`, byte 7 (zero-based) changed while the list
length, tags, following empty element, final string and both cursors stayed
correct. The source and independent reference decode agree. The literal
vector in [wire.test.mjs](wire.test.mjs) guards against a mistake shared by
the encoder and its generated cases. The [js_of_ocaml integer representation](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/manual/runtime-representation.mld#L31-L40)
motivates restricting generated signed integers to the 32-bit intersection.

## 2. How can a successful write leave the sender's old bytes behind?

**Source evidence.** The [writer](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/write.ml#L167-L175)
computes the end position before calling a [unit-returning primitive](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/common.ml#L154-L172).
[Issue 22's interface explanation](https://github.com/janestreet/bin_prot/issues/22#issuecomment-641408286)
explains why the write returns a position and the read mutates a position
reference. Neither cursor independently checks payload content.

The [native implementation](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/blit_stubs.c#L38-L54)
uses a bytes pointer and copies the requested range. The
[release](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/runtime.js#L47-L56)
and [development](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/runtime.js#L47-L56)
JS wrappers route both types to the string helper. In js_of_ocaml 6.5.0,
[the default flag](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/compiler/lib/config.ml#L108)
and [official runtime manual](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/manual/runtime-representation.mld#L61-L80)
distinguish JS strings from mutable `MlBytes` objects. The latter have
[a length field called `.l`](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/runtime/js/mlBytes.js#L550-L555).
The [JS string length routine](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/runtime/js/mlBytes.js#L848-L852)
reads `.length`.

**Mechanism inferred from source and checked experimentally.** With an
`MlBytes` object the string length is undefined. The [string conversion](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/runtime/js/mlBytes.js#L609-L624)
therefore produces an empty typed array. The [bigstring helper](https://github.com/ocsigen/js_of_ocaml/blob/44b38d62dd8c215005ab6d4f6b860f2c6a5ab385/runtime/js/bigstring.js#L72-L114)
copies an empty slice and returns normally. Changing the bytes stub's linker
dependency and call selects the bytes conversion. I tested that prediction
against every recorded field. I did not instrument intermediate JS values.

**Controls.** For each compiled runtime, the original JS output matched the
prediction that *only* bytes payloads retain the fill. All 256 string cases
passed. Native decoded the same changed values as JS from the actual JS
wire, yet both backends decoded every independently constructed reference.
Every one-byte truncation raised the expected exception, consistent with
[the buffer checks](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/src/common.ml#L86-L99).
Switching only the JS helper restored all 768 executions. This narrows the
cause to the tested writer path.

## 3. What does another suite add to existing coverage?

**Prior work.** Upstream already checks [serialized bytes and round trips](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/test/test_std.ml#L34-L60)
for [empty, text and binary examples](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/test/test_std.ml#L99-L133),
and exercises [string length transitions](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/test/bin_prot_test.ml#L199-L216).
Those tests could expose this failure under the affected setup. The public
source alone does not establish which configurations upstream runs.
The related [js_of_ocaml PR 2273](https://github.com/ocsigen/js_of_ocaml/pull/2273)
addresses raw offsets in the bigstring primitives, including Fortran
layouts. This probe uses C-layout buffers and reaches the failure at
offset zero. [Issue 1456](https://github.com/ocsigen/js_of_ocaml/issues/1456#issuecomment-1525235032)
concerns a separate Marshal string representation issue. Neither is direct
evidence of this bin_prot failure.

| Candidate | Strength | Evidence gap or cost |
|---|---|---|
| Extend the [prior JS replay](../../fixes/janestreet-bin-prot/replay.mjs) | Fast coverage of older runtimes and low-level source offsets | Extracted helpers bypass the compiler, linker and message codec |
| Add only a small OCaml regression | Fits the upstream test style and isolates the repair | One destination fill can hide a skipped write. A round trip alone lacks independent format evidence |
| Compile the same probe twice, compare to a separate encoder and send JS output to native | Tests framing, state dependence and the receiving process independently | Requires an OCaml switch and a bounded second implementation |

**Decision.** Implement the third option here. Keep the small OCaml test as
the proposed upstream change. Claessen and Hughes's [QuickCheck paper](https://research.chalmers.se/en/publication/237427)
motivates explicit properties and custom generators. Yang, Chen, Eide and
Regehr's [Csmith paper](https://www.flux.utah.edu/paper/yang-pldi11/)
motivates restricting randomized tests to values with well-defined behavior.
The paired-fill test and cross-process protocol are engineering choices for
this suite. Neither paper evaluates bin_prot.

## Provenance and limits

- I read the pinned checkout sources and used GitHub's public repository
  search for bin_prot issues, pull requests and commits, and js_of_ocaml
  history around `bin_prot`, `bigstring bytes` and `use-js-string`. The
  bin_prot searches returned 22 issues and 14 PRs. I found no title describing
  this specific skipped payload. This is a search observation, with no claim
  about private work, completeness or priority. The most recent commit
  returned was [13a8eb4](https://github.com/janestreet/bin_prot/commit/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa).
  For the two papers, I checked the university publication records and
  abstracts.
- [The release's dependency file](https://github.com/janestreet/bin_prot/blob/2cd58a8cd74b5fa1f28d63cbc4deaf6665b82525/bin_prot.opam)
  matches the v0.17 switch. [The development build](https://github.com/janestreet/bin_prot/blob/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa/src/dune)
  has different dependencies. In the second comparison only its JS file
  was substituted. Both experiments used OCaml 5.3.0, Dune 3.25.0,
  js_of_ocaml 6.5.0 and Node 26.13.0 on macOS arm64.
- I ran the suite from a standalone copy and reproduced [results.json](results.json)
  byte for byte. Applying the prior patch file separately produced the same
  development runtime hash (`17d90aca…`) and passed strict mode. The unmodified
  candidate and installed package both exited 1 at `bytes-001-a` in strict mode.
- With `--seed 42 --json`, the input SHA-256 was
  `ff4d6ddef7a60c50e002ba3b134f5612f627a72446acafb91c33a5c526d537c6`.
  Each original JS run again failed 504/768, and each corrected JS and native
  run passed 768/768. Original JS stream SHA-256 was
  `a91be618e35bc75edf2e1e2ced1ad2b59f55d10d3d996dad337706a0080070fd`,
  corrected JS was `6269f7060fc3709dd7fba09f577dad6860a7a955dcf9de154b93c7c5a0076f71`.
  The counts are similar by construction. The second seed checks reproducibility
  under different bytes, offsets and shapes.
- I used Codex to help implement and review the probe, generator and checks. The measured outcomes apply to the cases above.
