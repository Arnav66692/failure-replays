# Wire conformance plan · 2026-12-11

An OCaml maintainer needs to know if a JavaScript build silently writes stale
bytes while both cursors and the decoded length look correct. Prior evidence
is the [compiled probe](../../fixes/janestreet-bin-prot/compiled/README.md)
and [two-line fix](../../fixes/janestreet-bin-prot/bin-prot-js-bytes.patch).
Leave that work intact. Keep this suite runnable from a copy of this directory.

## Three questions before building

1. What exact bytes do the published format and release implementations require at the length and signed integer transitions, including inside composites?
2. Where do native and default JS diverge, and how can a test separate a faulty writer from a faulty reader or an error in the reference?
3. Which gap remains after upstream tests and the existing repro, and what small, reviewable addition would cover it?

Read pinned source, official tests, public issue history and primary testing
research. Weigh extending the stub replay, adding more round trips and
building an independent differential harness. Preserve citations and separate
observations from recommendations in RESEARCH.md.

## Experiment and acceptance criteria

1. Build one OCaml probe twice from clean, pinned Git objects, in private scratch
   space. First measure the unmodified release. Also isolate the development
   JS runtime on the same release library. Compare each against the equivalent
   local bytes-only repair. Record the exact revisions and tool versions.
2. Generate deterministic cases from an explicit seed. Exercise bytes, a
   matched string control and nested messages. Cover zero, one, 127/128,
   65535/65536, binary values, variable starting offsets and guard bytes.
   Retain the smallest nonempty example alongside empty input. Keep counts
   by family and separate the two experiments.
3. Independently encode the schema from the specification. Check every output
   byte, size, write and read positions, source preservation and round trip.
   Decode reference input independently and require rejection of one-byte
   truncation. Make the diagnostic distinguish bad writes and bad reads.
4. Require zero native failures, exact agreement on controls, and a reproducible
   original JS failure with correct positions and stale payload. Require zero
   corrected failures and byte equality across the two compiled backends.
   Require a deliberately perturbed result to fail the checker even if both
   backends agree. Treat a missing case or unexpected baseline as a failed run.
5. Save machine-readable results and a minimal trace. Repeat the experiment with another seed.
