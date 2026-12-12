# How I check a successful write

A writer and reader can make the same mistake. I compare their work with a third implementation that writes the expected bytes directly from the format. The [first probe](../../fixes/janestreet-bin-prot/compiled/README.md) and [two-line patch](../../fixes/janestreet-bin-prot/bin-prot-js-bytes.patch) give me a failure I can reproduce.

## Inputs

I compile the same OCaml probe to native code and JavaScript. I test the release library with the released and development JavaScript runtimes, then repeat both builds with only the bytes helper changed.

The seeded corpus pairs mutable bytes with strings and nests them in messages. It includes empty inputs, one byte, 127 and 128 bytes, 65,535 and 65,536 bytes, binary payloads, nonzero offsets and guard bytes. I vary the destination fill to distinguish a stale byte from a wrong length.

## Pass criteria

1. The native build and string controls must match the independent encoder. I check every byte, the size, both cursor positions and the original source.
2. The original JS writer must reproduce the stale payload with the correct final position. Reading independently encoded data separates a writer failure from a reader failure.
3. Both patched builds must match the reference and round-trip every case. Both readers must reject a one-byte truncation.
4. The checker must reject a deliberately altered result even if the two backends agree. A missing case or changed baseline also fails the run.

[Results and second seed](README.md) · [Trace hashes](results.json) · [Sources](RESEARCH.md)
