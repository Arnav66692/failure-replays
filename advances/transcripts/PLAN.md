# Plan before implementation · 2026-12-11

**Reviewer and decision.** An SDK maintainer needs to know whether an upgrade changes which calls an application would see. Compare a synthetic completed turn with the typed and serialized results of two pinned Python releases per vendor. Make a dropped middle call visible in the first 20 seconds.

## Three research questions

1. Which public Python paths promise which call families? Check pinned model definitions, parser implementations, issue histories and merged changes before choosing a regression target.
2. What can an independent reference detect that a count, ID check or a single round trip misses? Examine upstream tests and published testing methods. Compare adding an upstream parser patch, a fixture-only assertion and an offline compatibility check.
3. Which narrow fail-closed boundary demonstrably helps without dispatching or reconstructing missing calls? Check supported identity and payload semantics, test explicit losses, and select a small improvement a maintainer can review separately.

## Protocol and acceptance bars

- Use only public sources, released distributions and hand-written synthetic turns. Use no live requests, keys, user transcripts or tool execution.
- Pin two real versions per vendor if available and record exact dependencies. Run equivalent fixtures across versions. Hand-author expected ordered calls separately from the adapter that observes the SDK. Check actual runtime types, response and call identity, kind, name, and exact payloads. Preserve argument strings including whitespace. Compare object inputs structurally with JSON types and numeric precision intact.
- Include mixed families where supported, repeated names with distinct IDs, interleaving, duplicate IDs, and at least one realistic deletion, reorder, ID substitution and payload mutation. Keep live SDK observations separate from injected failures. Include a conforming control and a restored turn. Do not label an intentional limitation a new SDK regression.
- **Before** count divergent turns that an unguarded consumer would accept. **After** require zero accepted divergent or invalid turns and zero rejected supported conforming controls. Report denominators and call counts. A blocked turn is never a recovered one. An upstream fix should make the strict conformance check improve without changing the independent reference.
- Retain the offline tests, synthetic fixtures, observations and pinned dependencies.
