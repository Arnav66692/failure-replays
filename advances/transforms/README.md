# M4 Hourly, 414 series and 19,872 forecasts

I forecast the next 48 hours for every series in [M4 Hourly](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/README.md). My recursive blend scored **0.370921 OWA**, 9.44% below the best hourly submission when I rescored its archived forecasts. Lower is better.

I published the [evaluation plan](https://github.com/Arnav66692/failure-replays/commit/db0eafe7d9d791fa1eccd7d1e90f2d8e397f8504) and then [froze every forecast](https://github.com/Arnav66692/failure-replays/commit/fb246da41ffd5ac707707f6bfeb93f432979ec6c) before retrieving the test file and published scores for this run. The competition had already closed and the answers were public. This is a retrospective comparison on one frequency group. I did not enter M4.

| Forecast | sMAPE (%) | MASE | OWA |
|---|---:|---:|---:|
| [My blend](forecasts.csv) | **8.225806** | **0.705032** | **0.370921** |
| [238, Doornik, Hendry and Castle][238] | 8.912830 | 0.800639 | 0.409567 |
| [118, Smyl][118] | 9.328443 | 0.893046 | 0.440163 |
| [Repeat 24 hours][day] | 13.912273 | 1.193210 | 0.627503 |
| Repeat 168 hours | 12.695383 | 2.867223 | 0.943880 |
| [Official Naive2][naive2] | 18.382878 | 2.395040 | 1.000000 |
| Last value | 43.002987 | 11.607687 | 3.592924 |

I followed the organizers’ [error definitions][errors] and [aggregation][owa]. OWA averages the ratios of mean sMAPE and mean MASE to Naive2. Each series has equal weight. MASE uses the training mean absolute difference at lag 24.

The [workbook] uses three-decimal sMAPE and MASE as inputs to OWA. Using that convention, my score was 0.370921, below [all 49 numeric entries](scores.json#L76). The best was 0.409648 and the median was 0.794391. I excluded ten named benchmarks from that count. The table uses unrounded inputs.

My sMAPE was lower than Naive2 on 341 series, higher on 73 and tied on none. Resampling whole series 10,000 times gave a 95% percentile range of 0.3363 to 0.4100 for OWA. In an **exploratory** paired comparison with 238, I won 287 series on sMAPE, lost 127 and tied none. The OWA difference was −0.03865, with a paired range of −0.04954 to −0.02787. These ranges ignore dependence between series.

## Reproduce it

Run `./check m4` at the repository root with `uv`, `bsdtar` and base R installed. On Ubuntu the latter two are in `libarchive-tools` and `r-base-core`. The check uses a temporary directory and needs network access.

1. [Fetch](m4_fetch.py) only the pinned [training rows][train]. [Refit](m4_fit.py) without seeing the held-out data.
2. Fetch the [test rows][test], workbook and archived forecasts. [Score](m4_score.py) the committed CSV, verify the [lock](lock.json) and compare with [saved results](scores.json). The refit may differ by one four-decimal rounding unit across linear algebra libraries. My repeat run matched byte for byte.
3. [Recalculate in base R](verify_m4.R) for the blend, Naive2, 238 and 118. Python and R agreed to 12 significant digits on my run.

## What I tested

I used the last six 48-hour training blocks to choose lag sets, transformations, ridge penalties and blending weights. Each block used only earlier values. I retained 16 models, including daily and weekly repeats and autoregressions on levels, differences and logs. For each series, I weighted paths by the inverse fourth power of geometric mean loss across the six blocks. The loss was `(sMAPE / 12 + MASE) / 2`. The [saved validation scores](lock.json) cover the retained candidates and five blending powers over the final three blocks. I used those scores for selection.

The blend determines accuracy. [Replay](replay.py) updates scaling statistics as the training prefix grows. Across seven origins it processed 1,060,086 scaler inputs versus 6,168,666 for recomputation. Rerunning all 2,225,664 model steps with the same coefficients and fresh prefix statistics changed outputs by at most 8.03 × 10⁻⁸. Ridge fitting still reads each prefix.

[Offline demo and MLForecast comparison](REPLAY.md) · [Floating-point limits](RESEARCH.md) · [Training tests](test_m4_fit.py) · [Scoring tests](test_m4_score.py)

[train]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Dataset/Train/Hourly-train.csv
[test]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Dataset/Test/Hourly-test.csv
[errors]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Benchmarks%20and%20Evaluation.R#L17-L36
[owa]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Benchmarks%20and%20Evaluation.R#L148-L160
[workbook]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Evaluation%20and%20Ranks.xlsx
[day]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Point%20Forecasts/submission-sNaive.rar
[naive2]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Point%20Forecasts/submission-Naive2.rar
[238]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Point%20Forecasts/submission-238.rar
[118]: https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Point%20Forecasts/submission-118.rar
