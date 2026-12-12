"""Compare the unmodified Git checkout, per-origin transfer and two replays."""

import json
import platform
import subprocess
import warnings
from dataclasses import asdict
from functools import partial
from importlib.metadata import version
from pathlib import Path

import mlforecast
import numpy as np
import pandas as pd
from coreforecast.grouped_array import GroupedArray
from coreforecast.scalers import LocalStandardScaler as CoreScaler
from mlforecast import MLForecast
from mlforecast.lag_transforms import RollingMean
from mlforecast.target_transforms import Differences, LocalStandardScaler
from sklearn.linear_model import LinearRegression

from reference import recompute
from replay import Model, Work, replay

REVISION = "33d080b847fa2937a4f81693461f679fc6087f0e"
NAME = "LinearRegression"
KEYS = ["unique_id", "ds"]
TOLERANCE = 1e-9


def verify_source():
    source = Path(mlforecast.__file__).resolve().parents[1]

    def git(*args):
        return subprocess.check_output(["git", "-C", source, *args], text=True).strip()

    if git("rev-parse", "HEAD") != REVISION or git(
        "status", "--porcelain", "--", "mlforecast"
    ):
        raise RuntimeError("use a clean editable checkout of " + REVISION)


def fixture(case):
    # Recreate #843 exactly in the first case. Add a separate stress panel.
    if case == "decimal_plateau":
        y = [19.99] * 18 + [5.0, 9.0, 4.0, 7.0, 8.0, 20.0]
        return pd.DataFrame(
            {
                "unique_id": "a",
                "ds": pd.date_range("2020-01-01", periods=len(y)),
                "y": y,
            }
        )
    extended = case == "level_shift"
    rng = np.random.default_rng(0)
    frames = []
    lengths = [26, 34, 43] if extended else [13, 16, 20]
    for i, (uid, size) in enumerate(zip("abc", lengths)):
        y = np.cumsum(rng.normal(size=size)) * (i + 1) + 10 * i
        if extended:
            y[:10] = 4.0 + i
            y[size // 2 :] += (i + 1) * 50.0
        frames.append(
            pd.DataFrame(
                {
                    "unique_id": uid,
                    "ds": pd.date_range("2020-01-01", periods=size),
                    "y": y,
                }
            )
        )
    data = pd.concat(frames)
    return data.sample(frac=1, random_state=7) if extended else data


def compare(case, difference, scale):
    extended = case == "level_shift"
    h = 3 if extended else 2
    lags = [1, 7] if extended else [1]
    transforms = [Differences([1])] if difference else []
    if scale:
        transforms.append(LocalStandardScaler())
    data = fixture(case)
    fcst = MLForecast(
        models=[LinearRegression()],
        freq="D",
        lags=lags,
        lag_transforms={1: [RollingMean(3)]} if extended else None,
        target_transforms=transforms or None,
    ).fit(data, fitted=True)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", "Computing recursive fitted values for h>1")
        stock = fcst.forecast_fitted_values(h=h).set_index(KEYS, verify_integrity=True)
    valid = set(
        fcst.forecast_fitted_values().set_index(KEYS, verify_integrity=True).index
    )
    groups = {
        uid: g.sort_values("ds").reset_index(drop=True)
        for uid, g in data.groupby("unique_id")
    }
    baseline = {}
    history_rows = 0
    for uid, group in groups.items():
        for target in range(h, len(group)):
            end = target - h + 1
            if not all((uid, group.ds[i]) in valid for i in range(end, target + 1)):
                continue
            hist = group.iloc[:end]
            history_rows += len(hist)
            pred = fcst.transfer(hist).predict(h).iloc[-1]
            key = (uid, group.ds[target])
            if (pred.unique_id, pred.ds) != key or stock.loc[key, "y"] != group.y[
                target
            ]:
                raise AssertionError("transfer or stock target misaligned")
            baseline[key] = pred[NAME]
    if set(stock.index) != set(baseline) or not stock.h.eq(h).all() or not baseline:
        raise AssertionError("missing or extra stock targets")
    expected = np.array(list(baseline.values()))
    actual = np.array([stock.loc[k, NAME] for k in baseline])
    bad = int(np.count_nonzero(~np.isclose(actual, expected)))
    if not np.isfinite([actual, expected]).all() or bool(bad) != scale:
        raise AssertionError("stock failure or control did not reproduce")
    result = {
        "panel": case,
        "first_difference": difference,
        "standardize": scale,
        "h": h,
        "targets": len(expected),
        "stock_mismatches_np_isclose": bad,
        "transfer_history_rows": history_rows,
    }
    if not scale:
        return result  # Plain and Differences-only cases are stock controls.

    trained = fcst.models_[NAME]
    weights = dict(zip(trained.feature_names_in_, trained.coef_, strict=True))
    model = Model(
        float(trained.intercept_),
        tuple((k, float(weights.pop(f"lag{k}"))) for k in lags),
        (3, float(weights.pop("rolling_mean_lag1_window_size3"))) if extended else None,
        difference,
    )
    if weights:
        raise AssertionError("unexpected model features")
    panel = {uid: group.y.tolist() for uid, group in groups.items()}
    for label, engine in [
        ("online", replay),
        ("ordered", partial(replay, core_mean=True)),
        ("raw_oracle", recompute),
    ]:
        work = Work()
        got = {}
        for row in engine(panel, model, h, work):
            key = (row.series, groups[row.series].ds[row.target])
            if key in got or row.target - row.origin != h:
                raise AssertionError("duplicate or misaligned target")
            got[key] = row.value
        if got.keys() != baseline.keys() or work.model_steps != h * len(baseline):
            raise AssertionError("origin set or model steps differ")
        values = np.array([got[k] for k in baseline])
        errors = np.abs(values - expected)
        mismatch = int(np.count_nonzero(errors > TOLERANCE))
        known_difference = case == "decimal_plateau" and label != "ordered"
        if not np.isfinite(values).all() or mismatch != (5 if known_difference else 0):
            raise AssertionError(f"{case} {label} had {mismatch} mismatches")
        result[label] = {
            "mismatches": mismatch,
            "max_abs_error": float(errors.max()),
            "work": asdict(work),
        }
    if result["raw_oracle"]["work"]["history_rows"] != history_rows:
        raise AssertionError("transfer and raw oracle did not read the same prefixes")
    if result["online"]["work"] != result["ordered"]["work"]:
        raise AssertionError("rounding policy changed logical work")
    return result


def boundary_checks():
    def grouped(values):
        return GroupedArray(
            np.asarray(values), np.array([0, len(values)], dtype="int32")
        )

    checks = []
    model = Model(1.0, ((1, 0.0),))
    high = 1.0000000000000004
    for values, diverges in (
        ([2.0, float(np.nextafter(2.0, 3.0)), 2.0], True),
        ([3.2] * 3, True),
        ([99.9] * 3, True),
        ([1.0, 1.0, high, high, 1.0, 1.0], True),
        ([high] * 4 + [1.0] * 6 + [high] * 2, False),
    ):
        scaler = CoreScaler().fit(grouped(values))
        actual = float(scaler.inverse_transform(grouped([1.0]))[0])
        panel = {"a": [*values, 0.0, 0.0]}
        work = Work()
        stable = list(replay(panel, model, 2, Work()))[-1].value
        ordered = list(replay(panel, model, 2, work, core_mean=True))[-1].value
        if (
            abs(stable - actual - int(diverges)) > TOLERANCE
            or abs(ordered - actual) > TOLERANCE
        ):
            raise AssertionError(
                "expected the unit-scale threshold to change the result"
            )
        checks.append(
            {
                "values": values,
                "core_std": float(scaler.stats_[0, 1]),
                "core_inverse": actual,
                "stable": stable,
                "ordered": ordered,
                "ordered_boundary_rows_all_origins": work.boundary_rows,
            }
        )
    return checks


if __name__ == "__main__":
    verify_source()
    packages = [
        "mlforecast",
        "coreforecast",
        "utilsforecast",
        "pandas",
        "numpy",
        "scikit-learn",
        "scipy",
        "narwhals",
    ]
    print(
        json.dumps(
            {
                "revision": REVISION,
                "python": platform.python_version(),
                "packages": {pkg: version(pkg) for pkg in packages},
                "absolute_tolerance": TOLERANCE,
                "cases": [
                    compare("issue_843", diff, scale)
                    for diff in (False, True)
                    for scale in (False, True)
                ]
                + [compare("level_shift", diff, True) for diff in (False, True)]
                + [compare("decimal_plateau", False, True)],
                "boundary_checks": boundary_checks(),
            },
            indent=2,
            allow_nan=False,
        )
    )
