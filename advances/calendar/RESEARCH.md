# What does the next valid local time mean?

Checked December 11, 2026 Pacific time.

## Which upstream behavior matters?

[UtilsForecast #375](https://github.com/Nixtla/utilsforecast/issues/375) describes Santiago and Cairo skipping midnight inside an existing series. [The grid generator](https://github.com/Nixtla/utilsforecast/blob/b169a929ac0bb13f675ed359eb94de996478b69d/utilsforecast/preprocessing.py#L167-L235) asks Polars for time ranges. [The subsequent join](https://github.com/Nixtla/utilsforecast/blob/b169a929ac0bb13f675ed359eb94de996478b69d/utilsforecast/preprocessing.py#L343-L395) can discard a real measurement if the grid key differs. [An earlier pandas issue](https://github.com/Nixtla/utilsforecast/issues/327) and [an existing regression](https://github.com/Nixtla/utilsforecast/blob/b169a929ac0bb13f675ed359eb94de996478b69d/tests/test_preprocessing.py#L731-L745) establish the importance of returning to the intended clock after a shifted first day.

[Issue #372](https://github.com/Nixtla/utilsforecast/issues/372) and [PR #373](https://github.com/Nixtla/utilsforecast/pull/373) concern bounds and folds. [Issue #371](https://github.com/Nixtla/utilsforecast/issues/371) and [PR #374](https://github.com/Nixtla/utilsforecast/pull/374) address grid alignment. [Issue #376](https://github.com/Nixtla/utilsforecast/issues/376) requests an error when a range is empty. Those changes overlap this file. The local version omits empty rows and does not claim to settle that API choice. Both PRs and #375 were open when checked. See [the contribution guide](https://github.com/Nixtla/utilsforecast/blob/b169a929ac0bb13f675ed359eb94de996478b69d/CONTRIBUTING.md) for the project’s patch policy.

## Why did the first repair lose data?

The earlier repair used pandas localization with a forward shift. [The implementation in pandas 2.3.3](https://github.com/pandas-dev/pandas/blob/9c8bc3e55188c8aff37207a74f1dd144980b8874/pandas/_libs/tslibs/tzconversion.pyx#L382-L402) computes the next hour boundary in the branch I tested. Clock transitions need not end on that boundary. The following local times came from direct runs on these fixture dates.

| Reference transition | Requested | Earlier repair | First valid |
|---|---|---|---|
| [Lord Howe, 2024-10-06](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/australasia#L208-L214) | 02:15 | 03:00 | 02:30 |
| [Kathmandu, 1986-01-01](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/asia#L3007-L3009) | 00:00 | 01:00 | 00:15 |
| [Chatham, 2024-09-29](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/australasia#L575-L587) | 03:15 | 04:00 | 03:45 |
| [Troll, 2024-03-31](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/antarctica#L228-L236) | 01:00 | 00:00 | 03:00 |

[Apia](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/australasia#L796-L800) lost the entire date. Inventing the next day's sample would conflate two calendar slots. [Santiago](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/southamerica#L1422) and [Cairo](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/africa#L338) test midnight shifts. [Havana](https://github.com/eggert/tz/blob/c1a16de52f3f882e09a2db040c05ebe168ef6b19/northamerica#L3565-L3571) tests repeated midnight. On a repeated clock an aware end may be later in UTC despite being earlier on the wall. The New York regressions exercise both directions.

## What can disprove this repair?

The implementation uses [Polars localization](https://github.com/pola-rs/polars/blob/py-1.31.0/py-polars/polars/series/datetime.py#L1371-L1400) with null on nonexistent times and checks both occurrences on folds. The separate [UTC-first reference](audit.py) uses [Python zoneinfo](https://github.com/python/cpython/blob/v3.12.13/Lib/zoneinfo/_zoneinfo.py#L114-L157) backed by the tzdata 2026.6 wheel. It checks each minute independently. The engines use related IANA rules, so this can expose implementation mistakes without independently validating any civil authority's rules.

[The package specification](https://github.com/Nixtla/utilsforecast/blob/b169a929ac0bb13f675ed359eb94de996478b69d/pyproject.toml#L29-L43) limits the Polars extra to 1.31. The 2.2 run is an additional compatibility observation. The release owner still needs to decide whether the intended behavior is first-valid-in-date or strict pandas parity for unusual gaps.
