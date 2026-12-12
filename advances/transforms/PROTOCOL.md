# M4 Hourly evaluation plan

I’m publishing this protocol before the scoring run reads the Hourly test values or the published scores. I’ll commit a digest of the forecasts before scoring them. The test data is public and the competition is closed. This retrospective comparison covers one frequency group.

## Population and scoring

I will use the [organizers’ archive at 6c1067e](https://github.com/Mcompetitions/M4-methods/tree/6c1067e5a57161249b17289a565178dc7a3fb3ca). I checked the [data description](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/README.md), training rows, metadata and [evaluation code](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Benchmarks%20and%20Evaluation.R#L17-L36). All 414 hourly series have 700 or 960 training observations. I will forecast all 48 steps from the end of each training series in one pass. No test observation may update a forecast. Missing IDs, duplicates, nonfinite predictions or undefined scores fail the run.

Primary measure is OWA, lower is better. I will average the sMAPE and MASE ratios to the official Naive2 forecasts, using aggregate means as in the [organizers’ R code](https://github.com/Mcompetitions/M4-methods/blob/6c1067e5a57161249b17289a565178dc7a3fb3ca/Benchmarks%20and%20Evaluation.R#L148-L160). Each series gets equal weight. Every point contributes 200 times absolute error divided by the sum of absolute actual and forecast, and absolute error divided by the series' training mean absolute difference at lag 24.

I will report all three metrics, compare with the last value, seasonal repeats at 24 and 168 hours, official Naive2 and the published hourly entries. I will report how many series beat Naive2 on sMAPE, including ties and losses. For a descriptive uncertainty check I will resample 414 whole series with replacement, 10,000 times with NumPy seed 843, recomputing OWA each time. The 2.5th and 97.5th percentiles do not account for dependence between series.

## Model decisions and lock

I will choose one recursive forecasting procedure using training data only. I can compare daily and weekly lag sets, level, log and difference transforms, regularization and forecast combinations on the last six complete 48-hour blocks in the training set. Each block is forecast from its preceding prefix. Per-series choices can use those same historical forecasts. No future block supplies features to an earlier prediction. I will use no external features, hidden dates, other entrants’ forecasts or test values for fitting or selection.

Before retrieving the official test CSV and published score workbook I will save the chosen configuration, source and prediction digests and training comparisons. The final model must use this project's recursive lag calculation. I will compare it against a direct, full-prefix calculation with the same coefficients and report the discrepancy separately from forecast accuracy. The replay optimization cannot earn credit for accuracy produced by a fitted model.

The main competitive check is lower OWA than Naive2, both seasonal repeats and the median valid published hourly entry. I will report failures as well as successes, show the best published hourly result and avoid a claim about the full leaderboard. I will not revise the forecaster after scoring. Any data or scoring repair must be disclosed.
