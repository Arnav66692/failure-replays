# Source and attribution

The patches are changes against the revisions below. The linked codebases and their notices retain their upstream terms. Each experiment's research notes link to the original issues and references.

| Material | Upstream revision | Files and notices |
|---|---|---|
| Bytes copy and regression | [Jane Street bin_prot](https://github.com/janestreet/bin_prot/tree/13a8eb43ed2ed6b3bb48ecd12a9f85996a3fc6fa) | [Patches](fixes/janestreet-bin-prot/) · [MIT license](third-party/bin_prot/LICENSE.md) · [Copyright](third-party/bin_prot/COPYRIGHT.txt) · [Tywith notice](third-party/bin_prot/LICENSE-Tywith.txt) |
| Informative candle merge and tests | [Freqtrade](https://github.com/freqtrade/freqtrade/tree/d4da5d012d9b8110438ea995671c877f1c848b6e) | [Patch](advances/quant/freqtrade-candle-close.patch) · [GPL v3](third-party/freqtrade/LICENSE) |
| Civil time grids and tests | [Nixtla UtilsForecast](https://github.com/Nixtla/utilsforecast/tree/b169a929ac0bb13f675ed359eb94de996478b69d) | [First patch](fixes/forecast/utilsforecast.patch) · [Revised patch](advances/calendar/calendar.patch) · [Apache 2.0](third-party/utilsforecast/LICENSE) |
| Precheck failure classification and tests | [wafer.space](https://github.com/wafer-space/platform.wafer.space/tree/683aa82e80117e0a814c5b9f6008bed216acfc64) | [Earlier patch for comparison](fixes/wafer-space/02-stop-retrying-design-errors.patch) · [Apache 2.0](third-party/platform.wafer.space/LICENSE) |

The programs read public fixtures or construct synthetic inputs. They do not ship the raw astronomy archives, exchange feeds or manufacturing layouts. The [photometry sources](advances/photometry/snapshots.py) and [retry references](advances/retries/evidence/sources.json) include checksums. The [EE samples](advances/ee/sample/) are generated shapes. The [GTC context](fixes/janestreet-gtc/) links to the motivating example.

These projects run independently of the upstream repositories. They are not official releases or submissions by any of the named organizations.

The [M4 comparison](advances/transforms/) uses the [organizers’ archive](https://github.com/Mcompetitions/M4-methods/tree/6c1067e5a57161249b17289a565178dc7a3fb3ca). The committed CSV contains my model’s forecasts. The [results](advances/transforms/scores.json) identify all 49 Hourly entries by their original submission IDs. The runner downloads the training data, test values, workbook and selected submission archives into a temporary directory. The [Run 2 comparison](advances/ee/RUN2.md) reads the public wafer.space reticle in the same way.
