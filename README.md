# Failure replays

[![Replays and M4 benchmark](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml/badge.svg)](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml)

I found a backtest using a price seven minutes before it existed, a serializer that returned success without copying the byte, and a chip ID that still scanned with metal missing. I built ten small tests that show the original failure and check what fixes it.

## M4 Hourly

I used the [recursive forecast code](advances/transforms/) to predict the next 48 hours for all 414 M4 Hourly series. I published the [scoring plan](https://github.com/Arnav66692/failure-replays/commit/db0eafe7d9d791fa1eccd7d1e90f2d8e397f8504) and [19,872 forecasts](https://github.com/Arnav66692/failure-replays/commit/fb246da41ffd5ac707707f6bfeb93f432979ec6c) before scoring them.

My model scored **0.370921 OWA**. Lower is better. I rescored the [strongest original Hourly entry](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Point%20Forecasts/submission-238.rar) on the same targets and got **0.409567**. That's a **9.44% reduction**. My model had lower sMAPE on 287 series and higher sMAPE on 127.

The [organizers’ workbook](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Evaluation%20and%20Ranks.xlsx) rounds the two component errors before calculating OWA. With that rounding, my score is below all 49 original Hourly entries. This is a retrospective comparison on a public test set. The competition is closed and this model has no official rank.

Run `./check m4` to refit the model and score the frozen forecasts in [Python](advances/transforms/m4_score.py) and [R](advances/transforms/verify_m4.R). [Scores, baselines and resampling results](advances/transforms/scores.json).

## Reproduce the one-byte failure

I sent one zero byte from JavaScript to OCaml. The receiver got `ff`. The length and both cursor positions were right. A zeroed buffer hid the bug. [The fix changes two lines.](fixes/janestreet-bin-prot/bin-prot-js-bytes.patch)

With Git and Node 22 or newer, run the original and patched writers against four pinned `js_of_ocaml` revisions and check the saved native round trips.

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
| [GF180 die IDs](advances/ee/) | On [43 public placements](advances/ee/RUN2.md), eight IDs were placeholders and one was stale. The geometry check also located all [441 synthetic defects](advances/ee/evidence/proof.json). | `./check ee` |
| [Calendar grids](advances/calendar/) | Exact matches went from 6 to 47 of 47 on each Polars version. All 513 original rows survived. [Grid comparison](advances/calendar/results.json) | `./check calendar` |
| [Recursive forecasts](advances/transforms/REPLAY.md) | Against a fresh calculation at each origin, upstream missed 214 of 254 targets. Stable replay missed five. Matching the library’s summation order missed zero. [Differences](advances/transforms/results.json) | `./check transforms` |
| [DuckDB interval lookup](advances/nested/) | Native ASOF missed or misselected 36 of 94 non-null requests. The two-tag query matched all 97 requests including nulls. [1.5.6](advances/nested/v1.5.6.json) · [2.0.1](advances/nested/v2.0.1.json) | `./check nested` |
| [Gaia and TESS](advances/photometry/) | Six Gaia rate fields lost usable units after a TESS VOTable read. The adapter restored all six and preserved 926 selected cells in either order. [File comparisons](advances/photometry/evidence/replay.json) | `./check photometry` |
| [Chip check retries](advances/retries/) | An earlier patch blamed the layout in four of five mixed failures. The audit kept all five for review. [Controls](advances/retries/evidence/mixed_prior.csv) · [Public incidents](advances/retries/evidence/sources.json) | `./check retries` |
| [Tool call transcripts](advances/transcripts/) | In each SDK pair, four of 15 synthetic turns changed. The guard blocked those four and passed the other 11. [Diffs](advances/transcripts/results.json) | `./check transcripts` |

## Reproduce the checks

Use Bash, Git, [uv](https://github.com/astral-sh/uv), Python 3.12 and Node 22+. The M4 benchmark also uses `bsdtar` and `Rscript` (Ubuntu packages `libarchive-tools` and `r-base-core`). Run one command above or `./check all` for all ten cases and M4. The [runner](check) uses temporary environments and downloads public dependencies and fixtures. No API keys, trading account, GPU or foundry files are needed. The [CI logs](https://github.com/Arnav66692/failure-replays/actions/workflows/replay.yml) show each case separately.

- Wire CI executes the JS stubs and audits the compiled traces. [Building both receivers](advances/wire/#compile-the-real-codecs) requires OCaml and Dune.
- The EE replay uses a public reticle and a separate synthetic sweep. The retry replay exercises the generator and parser with a specified wrapper exit. Production minutes saved are unknown.
- The recursive replay measures agreement with a reference calculation. The [M4 evaluation](advances/transforms/PROTOCOL.md) measures the accuracy of a fitted forecasting model. The two experiments share code.
- These are independent reproductions against pinned versions. Check the project guides for scope and [third-party notices](THIRD_PARTY.md) for source terms.

I used Codex for research, code, tests and review.
