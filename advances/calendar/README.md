# Keep observations across daylight saving changes

On Lord Howe Island, the clock jumped from 01:59 to 02:30 on October 6, 2024. In my test a daily observation scheduled for 02:15 landed at 02:30. [My first patch](../../fixes/forecast/utilsforecast.patch) looked for it at 03:00 and returned a null. I changed [the grid generator](calendar.patch) to find the first valid instant that day, then resume the original schedule.

## Run it

From `advances/calendar`, use the first command to read the [recorded results](results.json). The second rebuilds and tests all three versions with Python 3.12. It needs Bash, Git, tar, uv, sha256sum or shasum and network access to GitHub and Python packages.

```sh
python3 -B demo.py
bash verify.sh
```

[The script](verify.sh) checks the earlier patch hash and applies each patch separately to [Nixtla/utilsforecast at b169a92](https://github.com/Nixtla/utilsforecast/tree/b169a929ac0bb13f675ed359eb94de996478b69d) in temporary directories. It compares six live runs with the recorded summary.

## What I measured

I tested 47 constructed schedules and precision variants on real civil calendars across ten zones. Each repaired run retained **513 observations** and inserted **85 missing rows**.

| Polars | Code | Exact grids | Raised | Input rows in failed calls | Observations missing from returned grids |
|---|---|---:|---:|---:|---:|
| 1.31.0 | Upstream | 6 | 30 | 354 | 69 |
| 2.2.0 | Upstream | 6 | 9 | 102 | 108 |
| Each | Earlier patch | 21 | 0 | 0 | 99 |
| Each | Current patch | 47 | 0 | 0 | 0 |

The earlier patch lost 30 observations at the wrong end of a clock gap, 45 with a shifted first observation and 24 with explicit nanosecond bounds. The counts apply to each Polars version. Calls that raised returned no grid.

[My independent check](audit.py) converts every UTC minute over 72 hours with Python zoneinfo. It compares series IDs, UTC ticks, values, row markers and schema. It caught four deliberate changes including a lost null measurement and a wrong choice of repeated hour.

The patched preprocessing suite passed **1,770 tests** on Polars 1.31.0 with four pandas warnings. On 2.2.0, beyond the published dependency range, I ran only the **38 calendar and hourly regressions**. All passed.

## Limits

I independently checked daily, weekly and monthly steps. Hourly and UTC behavior stays unchanged. The search assumes whole-second transitions and one discontinuity per day. It skips completely missing dates and drops empty-series placeholders. A repeated time keeps the observed occurrence per series. Two observations at the same wall time in that series raise an error.

An isolated shifted start cannot identify the intended clock. Supply a naive local start in that case. [Issue 375](https://github.com/Nixtla/utilsforecast/issues/375) and [the source notes](RESEARCH.md) cover the original failure, overlapping patches and open scheduling choices.
