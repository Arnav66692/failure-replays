# Repeated errors and the cost of retrying

Checked December 11, 2026 Pacific time. The question was whether a maintainer could distinguish a predictable input rejection from a repeated tool failure and quantify the retries eligible for review.

## What the public histories establish

[Platform issue 460](https://github.com/wafer-space/platform.wafer.space/issues/460) was open with no comments at the check. The report describes four chip-on-board (CoB) runs using a legacy ID cell on November 4. The reported status table yields four originals and twelve explicitly linked retries. Ten retries reached the same missing-cell diagnostic. Two were cancelled. The reporter identifies `main-9b4e7da` and a shortened image digest. Neither that prefix nor a diagnostic summary is a complete record of the worker or input. The [transcription](issue460.json) includes no invented exit codes, hashes or runtimes.

[Issue 292](https://github.com/wafer-space/platform.wafer.space/issues/292) concerns a test-platform run under an earlier configuration. [The retry report](https://github.com/wafer-space/platform.wafer.space/issues/292#issuecomment-4904180821) lists the same eight failed decks in a different order for 411 and 413. The [later correction](https://github.com/wafer-space/platform.wafer.space/issues/292#issuecomment-4912333816) documents worker kills and cgroup memory events, overturning the earlier diagnosis. The [resource sweep](https://github.com/wafer-space/platform.wafer.space/issues/292#issuecomment-4919848777) reports an isolated eight-worker pass at 38.7 GiB peak usage and failure at a 32 GiB cap. The two platform failures were real reports. The memory experiments were the reporter's separate reproductions. This is a reproducible infrastructure failure. There is no basis for labeling it a random transient fault or a layout defect.

The [two-row transcription](issue292.json) uses `error` for the reported failed attempts. The original trigger was not specified. Its code is `unknown`. The two reports came from different environments and remain separate. I used public reports only. The [verification script](verify_public.py) parses the published status table independently, checks the eight-deck set equality and compares the five complete public text hashes with [the recorded fingerprints](evidence/sources.json).

No equally documented precheck timeout followed by recovery appeared in the reviewed histories. [Issue 352](https://github.com/wafer-space/platform.wafer.space/issues/352) describes a potential transient output retrieval problem. [Issue 468](https://github.com/wafer-space/platform.wafer.space/issues/468) discusses timeout enforcement and explicitly distinguishes a risk from an observed production incident. The demo's recovered timeout is generated. [Issue 463](https://github.com/wafer-space/platform.wafer.space/issues/463) concerns a different download queue and was excluded.

## Why the original classification can fail

[PR 148](https://github.com/wafer-space/platform.wafer.space/pull/148) addressed deferred DRC results. At [the inspected platform revision](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/precheck_parser.py#L127-L165) incomplete tool results select a system error. [The analysis task](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/tasks_checks.py#L2061-L2098) also protects against lost output, consistent with [PR 231](https://github.com/wafer-space/platform.wafer.space/pull/231). [PR 290](https://github.com/wafer-space/platform.wafer.space/pull/290) supplies the resource configuration context for the test-platform issue. All three PRs were merged. Searches for 460, precheck retries and related classifications did not identify a merged fix for the early missing-cell case.

In [GenerateID 1.7.4](https://github.com/wafer-space/gf180mcu-precheck/blob/9b4e7dab6af073d02b81ecc368069540d2f67db9/scripts/klayout/generate_id.py#L41-L64), an invalid manufacturing ID is rejected first. Only then does the CoB path test for the QR cell. [The flow](https://github.com/wafer-space/gf180mcu-precheck/blob/9b4e7dab6af073d02b81ecc368069540d2f67db9/precheck.py#L444-L467) places this before both DRC tools. The [wrapper's FlowError handler](https://github.com/wafer-space/gf180mcu-precheck/blob/9b4e7dab6af073d02b81ecc368069540d2f67db9/precheck.py#L607-L622) motivates the assumed exit used only in local parser comparisons. Matching the source commit does not establish that the production container and local environment are identical.

## Local evidence and negative controls

The [stage replay](stage_replay.py) uses all eight [public examples](https://github.com/wafer-space/gf180mcu-example-layouts/tree/8996810e82a95fca8c7604912df89a91f7b9c7c4). KLayout creates controlled derivatives by renaming the QR cell to the legacy name. Independent gdstk inventory confirms cell presence on the original and absence on each derivative. The verdict check also uses the CoB flag and manufacturing ID length. No production geometry was recreated.

| Per eight examples | Child behavior | Upstream parser on failed output | Earlier local patch |
|---|---|---|---|
| Unchanged input with CoB | 8 exits of 0 | Omitted | Omitted |
| Renamed cell with CoB, twice | 16 exits of 1 with exact missing QR diagnostic | 16 system | 16 design |
| Renamed cell with malformed platform ID | 8 exits of 1 with ID-length error | 8 system | 8 system |
| Renamed cell without CoB | 8 exits of 0 | Omitted | Omitted |

See [upstream replay](evidence/upstream.csv) and [prior-patch replay](evidence/prior.csv). An exit of zero here only concerns GenerateID. In particular it establishes neither a valid QR payload nor manufacturability. The stage check agrees with the independent reader and invocation on all 40 cases. Repeats and controlled variants do not increase the count of independent designs.

A separate synthetic control appends a competing failure to the exact diagnostic. [The earlier patch](evidence/mixed_prior.csv) still labeled four cases as design, including an uppercase deck crash and a timestamped error. It preserved an explicit OSError. [Unmodified upstream](evidence/mixed_upstream.csv) returned system throughout. The evidence gate accepted the clean generated record and withheld all five conflicts. The mixed messages are adversarial test combinations. No claim is made that a real worker emitted those combinations.

## What the minutes mean

[Retry creation](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/check_operations.py#L31-L72) points retries at the original and caps them at three. [The scheduled operation](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/tasks_checks.py#L793-L845) processes error checks. The [model also creates linked updates and CoB changes](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/models.py#L2764-L2842). Counting every parent link would overstate retries.

The time basis is [container finish minus start](https://github.com/wafer-space/platform.wafer.space/blob/13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9/wafer_space/projects/models.py#L2911-L2929). An eligible estimate sums documented milliseconds for matched repeat errors and divides by 60,000. This assumes those attempts would have been suppressed without replacement work. It excludes original checks, cancellations and time spent waiting. A missing matched duration invalidates the aggregate estimate. The figure is container time, with no inference about queue delay, money or measured savings.

Both public estimates remain null. The most valuable missing evidence is a redacted export of complete wrapper outcomes, execution fingerprints, independent stage-input inventory and container intervals for the same retry families. A future shadow comparison could test whether a candidate ever recovers with unchanged inputs before any live policy change.

I selected these examples to test competing explanations. They cannot establish how often failures occur across the fleet.
