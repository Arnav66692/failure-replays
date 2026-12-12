# A five-minute candle arrived seven minutes early

At **04:48 UTC**, Freqtrade’s `merge_informative_pair` gave me the closing price of a candle that would **open at 04:50 and close at 04:55**. The last completed candle had closed at 04:45.

I reproduced this on [Freqtrade d4da5d0](https://github.com/freqtrade/freqtrade/tree/d4da5d012d9b8110438ea995671c877f1c848b6e) using its public XRP/ETH fixtures. The [patch](freqtrade-candle-close.patch) matches rows by actual close time. It leaves the public signature intact and adds ten regression cases.

## Try the saved example

From `advances/quant` with Python 3.12, run the [demo](demo.py) and the 11 adapter tests. Both use only the standard library and the bundled [Cutoff Audit](../../projects/quant/cutoffaudit/core.py).

```sh
python3 -B -S demo.py
python3 -B -m unittest discover -v
```

The demo rechecks [saved candle selections](evidence.json). The separate source replay below runs Freqtrade.

| Decision on October 11, 2019 UTC | Original close | Early by | Patched close |
|---|---|---:|---|
| 04:48 | 04:55 | 420 s | 04:45 |
| 04:51 | 04:55 | 240 s | 04:50 |
| 04:54 | 04:55 | 60 s | 04:50 |
| 04:57 | 04:55 | 0 s | 04:55 |
| 05:00 | 05:00 | 0 s | 05:00 |

I changed only the 04:55 closing price. Before the patch, four outputs changed. After the patch, only the 04:57 decision changed, the first point that could have used that price.

## Compare the controls

| Measurement | Original | Patched |
|---|---:|---:|
| Premature selections in six separately started windows of five decisions each | 18 / 30 | 0 / 30 |
| Wrong direction flag, `close > open` | 14 / 30 | 0 / 30 |
| Wrong choices on aligned 1-minute and 5-minute inputs | 0 / 90 | 0 / 90 |
| Wrong exact matches with forward fill off | 0 / 30 | 0 / 30 |
| Stale choices in the raw minute file with gaps | 587 / 2,469 | 0 / 2,469 |

These populations overlap. I constructed cutoffs from bar closes to isolate startup behavior. The fixtures do not contain client receipts or trading decisions. The raw minute check bypasses optional gap filling. The [analysis](RESEARCH.md) explains why the original startup fill looks ahead and when the patch permits an older candle to seed the first row.

## Rebuild from source

Use Git and uv from this directory. The [verifier](verify.py) checks the revision, patch and fixture hashes, then applies the patch in a disposable clone. I tested Python 3.12.13 and pandas 3.1.1.

```sh
work="$(mktemp -d)"
git init -q "$work/freqtrade"
git -C "$work/freqtrade" fetch --depth 1 https://github.com/freqtrade/freqtrade.git d4da5d012d9b8110438ea995671c877f1c848b6e
git -C "$work/freqtrade" checkout --detach FETCH_HEAD
uv venv --python 3.12 "$work/venv"
py="$work/venv/bin/python"
uv pip install --python "$py" -r "$work/freqtrade/requirements-hyperopt.txt" -r requirements-review.txt
"$py" -B verify.py "$work/freqtrade"
```

All 35 original helper tests passed. Adding only the regressions produced the expected eight failures and 37 passes. With the complete patch, **207 selected tests passed** across `tests/strategy` and `tests/data/test_converter.py`. I did not run the entire Freqtrade suite.

## Audit a different file

Supply one instrument, feed and interval per invocation. Use unique IDs, integer UTC nanoseconds on a common clock and UTF-8 CSV.

- `candles.csv` has columns `source_id,open_ns,close_ns,value,receipt_ns`. Omit the entire receipt column to assume availability at close. Otherwise supply every receipt. Values compare as text.
- `choices.csv` has columns `query_id,cutoff_ns,selected_id`. Leave the last cell blank for a missing selection.

```sh
python3 -B candle_audit.py candles.csv choices.csv
```

The [adapter](candle_audit.py) requires both close and receipt at or before the cutoff. It selects the latest eligible open and then its latest available version. It rejects indistinguishable versions and imposes no startup age limit. Exit 0 means agreement, 1 means differences and 2 means invalid input.

I used Codex for research, implementation and testing. This is a local patch against the cited revision. Freqtrade’s [contribution guide](https://github.com/freqtrade/freqtrade/blob/d4da5d012d9b8110438ea995671c877f1c848b6e/CONTRIBUTING.md#L10-L35) requires personal review, human-written discussion and disclosure of AI assistance.
