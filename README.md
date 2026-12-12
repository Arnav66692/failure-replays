# Failure replays

[![Run the ten checks](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml/badge.svg)](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml)

I sent one zero byte from JavaScript to OCaml. The receiver got `ff`. The length was right, the cursor moved to the right position, and the write returned success.

The test only caught it because I filled the destination buffer with `ff` first. A zeroed buffer hid the bug. [The fix changes two lines.](fixes/janestreet-bin-prot/bin-prot-js-bytes.patch)

I keep ten cases here where a second way of checking the answer caught something the first check missed. Each directory has a reproducer, a failure case and the measured limits of the fix.

## Try one

Run this from the repository root with Node 22 or newer. It fetches pinned Git objects and runs the original and patched JavaScript against four versions of the OCaml runtime. It also checks the saved native round trips.

```sh
git clone https://github.com/Arnav66692/failure-replays.git
cd failure-replays
./check wire
```

For a quick offline example with just Python 3.12, run `python3 -B advances/quant/demo.py`. At 04:48 the original strategy used a candle that would close at 04:55. The corrected selection closed at 04:45.

## What failed and what changed

| Case | Result on the tested inputs | Run |
|---|---|---|
| [OCaml ↔ JavaScript](advances/wire/) | On each of two JS builds, incorrect payloads at the native reader fell from 504 of 768 to zero. [Compiled traces](advances/wire/results.json) | `./check wire` |
| [Forecast cutoffs](advances/quant/) | Freqtrade picked 18 future closes in 30 decisions. The patch picked none. [Selections](advances/quant/evidence.json) | `./check quant` |
| [Distributed scoring](advances/ai/) | Averaging worker scores flipped five of 276 model comparisons. Combining the sums first preserved every pair. [Three CPU workers](advances/ai/results.json) | `./check ai` |
| [GF180 die IDs](advances/ee/) | QR decoding still returned the assigned ID in 390 damaged layouts. The marker check located all 220 missing and 221 extra modules. [Geometry checks](advances/ee/evidence/proof.json) | `./check ee` |
| [Calendar grids](advances/calendar/) | Exact matches went from 6 to 47 of 47 on each Polars version. All 513 original rows survived. [Grid comparison](advances/calendar/results.json) | `./check calendar` |
| [Recursive forecasts](advances/transforms/) | Against a fresh calculation at each origin, upstream missed 214 of 254 targets. Stable replay missed five. Matching the library’s summation order missed zero. [Differences](advances/transforms/results.json) | `./check transforms` |
| [DuckDB interval lookup](advances/nested/) | Native ASOF missed or misselected 36 of 94 non-null requests. The two-tag query matched all 97 requests including nulls. [1.5.6](advances/nested/v1.5.6.json) · [2.0.1](advances/nested/v2.0.1.json) | `./check nested` |
| [Gaia and TESS](advances/photometry/) | Six Gaia rate fields lost usable units after a TESS VOTable read. The adapter restored all six and preserved 926 selected cells in either order. [File comparisons](advances/photometry/evidence/replay.json) | `./check photometry` |
| [Chip check retries](advances/retries/) | An earlier patch blamed the layout in four of five mixed failures. The audit kept all five for review. [Controls](advances/retries/evidence/mixed_prior.csv) · [Public incidents](advances/retries/evidence/sources.json) | `./check retries` |
| [Tool call transcripts](advances/transcripts/) | In each SDK pair, four of 15 synthetic turns changed. The guard blocked those four and passed the other 11. [Diffs](advances/transcripts/results.json) | `./check transcripts` |

## Reproduce the checks

Use Bash, Git, [uv](https://github.com/astral-sh/uv), Python 3.12 and Node 22+. Run one command above or `./check all`. The [runner](check) uses temporary environments and downloads public dependencies and fixtures. No API keys, trading account, GPU or foundry files are needed. The [CI logs](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml) show each case separately.

- Wire CI executes the JS stubs and audits the compiled traces. [Building both receivers](advances/wire/#compile-the-real-codecs) requires OCaml and Dune.
- The EE sweep uses synthetic geometry. The retry replay exercises the generator and parser with a specified wrapper exit. Production minutes saved are unknown.
- The forecast replay tests agreement with a reference. Forecast accuracy is a separate question. [M4 Hourly evaluation protocol](advances/transforms/PROTOCOL.md).
- These are independent reproductions against pinned versions. Check the project guides for scope and [third-party notices](THIRD_PARTY.md) for source terms.

I used Codex for research, code, tests and review.
