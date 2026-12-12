# Which wafer.space retries merit a design review?

A test-platform check and its retry failed on the same eight DRC decks. The reporter later reproduced memory exhaustion and passed the isolated check with more memory. I built [an offline audit](retry_audit.py) to distinguish a repeated diagnostic from evidence of a design problem.

## Run it

From `advances/retries`, use Python 3.12. These commands need only the standard library.

```sh
python3 -B demo.py
python3 -B retry_audit.py issue460.json issue292.json
python3 -B -W error test_retry_audit.py
```

[Demo output](evidence/demo.txt) · [Per-root JSON](evidence/public.jsonl) · [23 tests](evidence/tests.txt) · [Input format and optional source replay](REPLAY.md)

## What I found

| Evidence | Result | Action |
|---|---|---|
| [Production #460](issue460.json) | 4 originals, 12 retries, 10 same-reason errors, 2 cancellations | Review the reported missing QR. Original inputs and full worker results are unavailable. |
| [Test platform #292](issue292.json) | 1 original and 1 retry, same eight decks | Investigate checker resources. Repetition alone provides no design verdict. |
| [Local generator replay](evidence/upstream.csv) | 40 runs on eight public examples and controlled variants. Independent reader agreed on all 40 cases. | The isolated missing-cell failure is reproducible for the tested CoB inputs. |
| [Generated mixed errors](evidence/mixed_prior.csv) | Earlier local patch returned design for 4 of 5 competing failures. The audit withheld all 5 and accepted the clean synthetic control. | Require direct stage evidence before marking a design candidate. |

For the generator comparison I ran GenerateID directly and checked the layout independently with gdstk. All 16 missing-QR attempts gave the same child error. Assuming a wrapper exit of 1, the upstream parser classified them as system failures and the earlier patch classified them as design failures. I did not run the platform worker. [Source notes](RESEARCH.md) link the public reports, follow-up diagnosis and exact revisions.

## Limits

**Minutes avoided are unknown for both public reports.** Neither supplies complete worker outcomes, execution fingerprints and container durations. Only the [synthetic demo](demo.py) models 90 and 30 seconds as two avoidable container minutes. It also models a timeout followed by recovery.

The audit reads redacted JSON. It cannot authenticate an export, reject a layout or cancel a job. A changed input, recovery or unresolved sibling excludes that group from the estimate. Measured savings remain null.
