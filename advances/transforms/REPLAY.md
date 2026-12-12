# Recursive forecasts with a changing scale

For [MLForecast #843](https://github.com/Nixtla/mlforecast/issues/843), can a fixed linear model recover the predictions from a fresh transfer at every origin without rereading every prefix? **Yes on the tested panels, with an important rounding caveat.** The ordered calculation matched all 254 scaled forecasts. The stable default differed on five forecasts involving a repeated decimal. This is a standalone experiment for maintainers. It leaves MLForecast unchanged.

## Try it offline

Run in this directory with Python 3.12 or newer. No third-party packages are needed for these commands.

```sh
python3 -B demo.py
python3 -B -m unittest -v test_replay
python3 -B demo.py --benchmark
```

For series `a`, origin 8, target 11, freezing the first scale gives **26.543313**. Both full recomputation and online replay give **26.166061**. Over three unequal series, the frozen control misses 159 of 162 targets. Online replay misses none. The [18 tests](test_replay.py) include a sequence that records every index read, checks for future leakage, exact row budgets and a numerical boundary that changes a prediction by one unit.

## Compare with MLForecast

[Saved API run](results.json) · [Source review and method](RESEARCH.md) · [Runner](verify_mlforecast.py)

Counts below are disagreements with `transfer(history).predict(h)` at the final step. Stock uses the issue's NumPy `isclose` defaults. Both replay modes must match within absolute error `1e-9` and zero relative tolerance, except for the five explicitly tested stable-mode discrepancies. The original plain and first-difference controls matched on 43/43 and 40/40 targets.

| Synthetic panel | h | Targets | Stock misses | Stable misses | Ordered misses |
|---|---:|---:|---:|---:|---:|
| Issue, lag 1 | 2 | 43 | 40 | 0 | 0 |
| Issue, first difference then scaling | 2 | 40 | 37 | 0 | 0 |
| Shuffled level shifts, lags 1 and 7, rolling mean of 3 | 3 | 76 | 64 | 0 | 0 |
| Same with first differences | 3 | 73 | 64 | 0 | 0 |
| Repeated 19.99 then changing values, lag 1 | 2 | 22 | 9 | 5 | 0 |

To repeat, use Git and uv with internet access for the public checkout and dependencies. The runner checks the imported source revision and rejects changes to its package directory.

```sh
scratch="$(mktemp -d)"
git clone --quiet --filter=blob:none https://github.com/Nixtla/mlforecast.git "$scratch/upstream"
git -C "$scratch/upstream" checkout --detach 33d080b847fa2937a4f81693461f679fc6087f0e
uv venv --python 3.12 "$scratch/venv"
py="$scratch/venv/bin/python"
uv pip install --python "$py" -r requirements.txt -e "$scratch/upstream"
"$py" -B verify_mlforecast.py > "$scratch/results.json"
```

## Cost of replay

[Measured scaling](scaling.json) uses three histories of lengths N−3, N and N+3. Both paths execute the same fixed three-step model with first differences, lags 1 and 7 and a rolling mean of 3. Rows count observations supplied to history processing. The milliseconds are medians of three local runs of the standard-library implementations on Apple silicon, including result collection. They exclude training and data generation. These timings say nothing about MLForecast runtime.

| N | Targets | Full rows | Online rows | Full ms | Online ms |
|---:|---:|---:|---:|---:|---:|
| 32 | 66 | 1,230 | 87 | 0.869 | 0.235 |
| 64 | 162 | 5,598 | 183 | 2.587 | 0.427 |
| 128 | 354 | 23,550 | 375 | 9.089 | 1.096 |
| 256 | 738 | 96,318 | 759 | 26.552 | 2.077 |
| 512 | 1,506 | 389,310 | 1,527 | 94.969 | 4.912 |

At N=512 the online path additionally standardizes 10,542 cached lag values. Both paths execute 4,518 model steps. The [raw-unit oracle](reference.py) uses an equivalent affine formula and never standardizes individual lag values. The separate API run supplied 3,971 history rows to transfer across five scaled cases. Replay read 296 observations. These are logical counts, excluding preprocessing and internal array passes.

## Reuse and limits

```python
from replay import Model, Work, replay

model = Model(0.2, ((1, 0.4), (7, -0.15)), rolling=(3, 0.35), difference=True)
work = Work()
rows = list(
    replay(
        {"a": list(range(16)), "b": list(range(22))},
        model,
        h=3,
        work=work,
        core_mean=True,
    )
)
```

- Supply finite float64 observations in chronological order per series, with regular spacing. Positions start at zero. Each forecast uses observed data through `origin` and ends at `target = origin + h`. The last h observations supply positions only. A short series emits no forecasts.
- [Replay](replay.py) uses fixed coefficients, local standardization, positive integer lags, one optional trailing mean at lag one and optional first differencing before scaling. Missing rows, pooled features, dynamic inputs, other transforms, arbitrary estimators and the special h=1 contract are outside this experiment.
- The stable default uses running moments. `core_mean=True` also reproduces CoreForecast 0.0.20's mean summation order. Its maximum observed error on the 254 targets was 2.85e−14 or less. Neither mode guarantees universal floating-point agreement.
- Near the unit-scale cutoff, each mode can recheck at most the first 32 cached transformed values. Total extra work is bounded by 528 sample visits per series. If a later origin falls in the ambiguity band, the generator raises `ValueError`. Discard partial output and use full recomputation for that series. The [research notes](RESEARCH.md) explain the cutoff and its limits.

See the [M4 Hourly results](README.md) for the separate held-out benchmark. The checks on this page are in-sample synthetic checks with fixed fitted coefficients. They establish no out-of-sample forecasting performance. AI assistants helped with research, implementation, tests and review.
