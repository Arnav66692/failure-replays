# When a later candle changes earlier rows

Local investigation, 11 December 2026. Target [Freqtrade develop, d4da5d0](https://github.com/freqtrade/freqtrade/tree/d4da5d012d9b8110438ea995671c877f1c848b6e). [Run the checks](README.md) or inspect the [measured outputs](evidence.json) and [standalone patch](freqtrade-candle-close.patch).

**Finding.** In a complete quarter hour of public XRP/ETH data, the first three 3m bars received the final close of the same unfinished 5m candle. At 04:48 UTC that candle had yet to open. Changing only its final price changed three earlier outputs. The patch eliminates these early effects while preserving the first legitimate use at 04:57.

## 1. When is an informative candle eligible?

Freqtrade [documents the merge as avoiding lookahead](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/strategy-customization.md#L728-L769), [recommends the helper for longer timeframes](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/strategy-customization.md#L1265-L1278) and [excludes incomplete candles](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/faq.md#L102-L104). The [timeframe example](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/utils.md#L214-L219) includes 3m and 5m. The [strategy validator](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/freqtrade/strategy/interface.py#L169-L176) allows an equal or longer informative interval and imposes no divisibility test.

A source date labels the open. The upstream discussions on [equal closing times](https://github.com/freqtrade/freqtrade/issues/4073#issuecomment-747210373) and [adjusting open labels](https://github.com/freqtrade/freqtrade/issues/12507#issuecomment-3518197487) support comparing closes. For complete, regular bars with forward filling, the reference is the most recent source open satisfying

```text
source_open + 5 minutes <= base_open + 3 minutes
```

I treat equality as eligible. A final close is unavailable before its interval ends. The actual delivery could be later. This lower bound alone proves an early selection. Without receipt data a passing comparison establishes agreement with the nominal close model only. The [CSV adapter](candle_audit.py) can use a later recorded receipt when one exists.

**Mechanism.** [Upstream preparation](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/freqtrade/strategy/strategy_helper.py#L26-L52) shifts a 5m open by two minutes for a 3m base. [The original merge](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/freqtrade/strategy/strategy_helper.py#L81-L109) keeps left keys and forward fills. Source keys between left bars disappear. To fill the leading blanks it then picks the source just before the first exact match, using that one row for every preceding blank.

For base opens 04:45, 04:48, 04:51, 04:54 and 04:57, the shifted keys are 04:42, 04:47, 04:52 and 04:57. Only 04:57 matches. Its predecessor 04:52 labels a candle that really opens at 04:50 and closes at 04:55. Copying that value to the 04:45 base open makes it available at 04:48, seven minutes early. After startup, missed keys can instead leave an older candle in place.

## 2. Does withholding future data change a result?

**Measured inputs.** [replay.py](replay.py) imports the checkout's public function, verifies the implementation path and checks SHA-256 for both original Feather files. The [one-minute file](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/tests/testdata/XRP_ETH-1m.feather) has 2,469 rows and the [five-minute file](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/tests/testdata/XRP_ETH-5m.feather) has 706. I took every UTC quarter hour with all 15 unique minute bars. Exactly six qualified. The 18 corresponding five-minute aggregates matched all five OHLCV fields from the second file. Each window starts a separate helper call with five resampled 3m bars, three overlapping 5m bars and the preceding 5m bar. Starts are listed in [evidence.json](evidence.json).

**Independent reference.** For each base close, a direct scan of original timestamps takes the maximum open at or before that close minus five minutes. It independently computes how early any selected row was and checks both against [Cutoff Audit's record selection](../../projects/quant/cutoffaudit/core.py). The replay verifies unchanged base columns and source open and close prices. The saved SHA-256 digests bind ordered query IDs, actual and expected source IDs, cutoff times, leads and value-change flags. The patch has its own digest. I also checked the six selection digests against the fixture blobs.

**Results.** Across 30 constructed decisions, 18 selected an unfinished candle. All 18 changed the close value and 14 changed the boolean feature `close > open`. The patch had zero of each. The first 04:48 result changed from 0.00140270 to 0.00140645. Three separate controls test the explanation.

| Check | Original | After patch |
|---|---|---|
| First window, replace only the 04:50 source close with that candle's high while holding base inputs fixed | Outputs 1–4 change | Only output 4 changes, at 04:57 |
| First window, truncate both inputs at each decision and compare that row with the full input | Positions 1–4 disagree | All five agree |
| Aligned 1m/5m in all six windows and exact-only 3m/5m | All 90 aligned choices and all 30 exact-only results correct | Same, including six nonempty exact matches |

The price perturbation is a counterfactual input, distinct from the observed data. Output 4's original prefix disagreement was a missing selection in the shortened input, not an early read. With the **raw gapped minute file**, the original selected 587 stale IDs, changed 574 closes and flipped 271 direction flags, with zero early reads. All three discrepancies went to zero. [Freqtrade can synthesize missing bars](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/freqtrade/data/converter/converter.py#L107-L151), so this separate check describes a direct helper call. Do not add the overlapping populations or extrapolate the startup counts to production.

## 3. Which repair respects existing behavior?

The [original equal-boundary tests](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/tests/strategy/test_strategy_helpers.py#L19-L71) and [monthly and disjoint-history tests](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/tests/strategy/test_strategy_helpers.py#L102-L150) constrain the repair. [PR 6707](https://github.com/freqtrade/freqtrade/pull/6707) covers the earlier ordered-merge implementation. [PR 12201](https://github.com/freqtrade/freqtrade/pull/12201) documents startup filling and a [review comment](https://github.com/freqtrade/freqtrade/pull/12201#issuecomment-3249706594) calls for checking actual dates. Those discussions motivated checking both missing bars and startup explicitly.

| Candidate | Reason for the decision |
|---|---|
| Remove the leading fill | Would lose the legitimate prior candle and still miss internal boundaries. |
| Require exact close equality everywhere | Useful when explicitly requested with `ffill=False`. It leaves ordinary between-close decisions empty. |
| Use a backward [pandas as-of join](https://github.com/pandas-dev/pandas/blob/3dcc6fbbbebc5e85dd3e83fe49b382ca7735cae1/pandas/core/reshape/merge.py#L647-L695) | Viable with key normalization. An initial probe using the old shifted keys hit incompatible UTC millisecond and microsecond types on pandas 3.1.1. |
| [Reindex](https://github.com/pandas-dev/pandas/blob/3dcc6fbbbebc5e85dd3e83fe49b382ca7735cae1/pandas/core/generic.py#L5275-L5310) whole source rows by actual close | Chosen. It preserves missing indicators in a selected row, works between boundaries and supports exact-only matching. Both the public helper and [cached decorator](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/freqtrade/strategy/informative_decorator.py#L312-L345) use this path. |

The patch uses calendar offsets for months and years on both sides. [Upstream's test generator](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/tests/conftest.py#L172-L207) distinguishes quarters and years from fixed durations. An intermediate repair counted a quarter as 90 days. The week ending September 30, 2024 must still see the April quarter. The July quarter closes October 1. The final regression tests cover this boundary, a leap year, 30 days versus a month, and a monthly base against quarterly inputs, each with both fill modes.

**Policy choice.** A source can seed the first row if its close is in the interval strictly after the first base close minus one informative duration and up to that base close, inclusive. Older disjoint history stays empty even if a future exact match is added. This is a proposed interpretation of startup behavior, not a documented universal age limit. Later carried rows do not expire. The general audit does not impose this filter. Cleaned inputs have unique source dates. Ambiguous duplicate timestamps, venue sequencing, calendar conventions other than the supplied UTC opens, throughput and full strategy behavior require separate evaluation.

## Evidence and contribution boundary

The [existing strategy-level analysis](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/lookahead-analysis.md#L51-L59) compares baseline and sliced backtests and [depends on triggered signals](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/docs/lookahead-analysis.md#L98-L103). The helper check compares every available row without placing orders or constructing a strategy. Temporal ordering also underlies Cerqueira, Torgo and Mozetič's [published forecasting study and repository](https://github.com/vcerqueira/experiments-performance_estimation/blob/659e079b98f4aff97dcf959391431fc6da4a9d82/README.md#L1-L21). Their [growing-window code](https://github.com/vcerqueira/experiments-performance_estimation/blob/659e079b98f4aff97dcf959391431fc6da4a9d82/src/estimation-procedures.r#L136-L155) tests a later block after training on earlier blocks. [Scikit-learn's time-series guidance](https://github.com/scikit-learn/scikit-learn/blob/25dee604bae18205b01548348388baf7a1cdfe0e/doc/modules/cross_validation.rst#L877-L905) describes the corresponding split principle. These are methodological analogies. The timing finding comes from the local reproducer.

A read-only search of Freqtrade issues and pull requests combined `merge_informative_pair` with `lookahead` and `3m`, and checked `merge_asof`, `informative lookahead` and `informative misaligned`. It surfaced related history without establishing whether another report already covers this exact case. The upstream [template](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/.github/PULL_REQUEST_TEMPLATE.md) and [contribution guide](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/CONTRIBUTING.md#L10-L35) call for disclosure and personal review. I used Codex for the local patch, tests and technical notes.
