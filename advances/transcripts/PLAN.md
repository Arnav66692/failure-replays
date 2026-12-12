# Do all the calls survive parsing?

I check what an application sees after a completed turn passes through an SDK. A turn can keep its response ID while losing a call in the middle. I compare each version with an independent list of expected calls so a defect shared by both versions still shows up.

## Inputs and controls

- I use synthetic responses and two pinned Python releases per vendor. The tests run offline and never execute a tool.
- The fixtures cover mixed call types, interleaved content and repeated names with distinct IDs. I write the expected order and payloads separately from the code that reads the SDK objects.
- I check the typed response and both whole-message dumps. The response ID, call IDs, call types, names and payloads must survive. Argument strings must match exactly, including whitespace. For structured inputs, object key order can change. Array order, value types and numeric precision must survive.
- I delete, reorder and edit calls separately to test the checker. These deliberate changes stay out of the SDK results.

## Pass criteria

The guard must block every changed or invalid turn and pass every matching control. If the SDK drops a call, the application receives none of that turn’s calls. The guard never guesses the missing payload.

[Results](README.md) · [Fixtures](fixtures.py) · [Expected calls](oracle.json) · [Sources](RESEARCH.md)
