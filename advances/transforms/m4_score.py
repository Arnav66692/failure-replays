"""Score the committed M4 forecasts against unmodified organizer files, offline."""

import argparse
import csv
import json
import math
from pathlib import Path

import numpy as np
from openpyxl import load_workbook

from m4_fetch import CSV_HASHES, check_blob, check_csv
from m4_fit import (
    DECIMALS,
    IDS,
    ORIGIN,
    REVISION,
    H,
    digest,
    error_metrics,
    read_rows,
    source_digests,
    training,
)

LOCK_COMMIT = "fb246da41ffd5ac707707f6bfeb93f432979ec6c"
LOCK_HASH = "78b97a4709091b1b8772cb0c231763a66d38f889e415daedf38d538d9262f21a"
SEED = 843
DRAWS = 10_000


def locked_forecasts(refit=None):
    lock_file = ORIGIN / "lock.json"
    if digest(lock_file) != LOCK_HASH:
        raise ValueError("training lock has changed")
    lock = json.loads(lock_file.read_text())
    if source_digests() != lock["sources_sha256"]:
        raise ValueError("forecast sources differ from the lock")
    path = ORIGIN / "forecasts.csv"
    if digest(path) != lock["forecast_sha256"]:
        raise ValueError("forecast CSV differs from the lock")
    predictions = np.asarray(read_rows(path, {H}))
    if refit is not None:
        other = np.asarray(read_rows(refit / "forecasts.csv", {H}))
        # Floating-point solver differences may straddle a rounding boundary.
        # Only committed values are scored, even on a different BLAS build.
        np.testing.assert_allclose(
            other, predictions, rtol=0, atol=10 ** (-DECIMALS) + 1e-9
        )
    return predictions, lock["forecast_sha256"]


def archived(path):
    """Submission files contain several frequencies and different row orders."""
    data = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        if next(reader) != ["id", *(f"F{i}" for i in range(1, H + 1))]:
            raise ValueError("unexpected archived forecast header")
        for uid, *row in reader:
            if not uid.startswith("H"):
                continue
            x = np.asarray(row, dtype=float)
            if uid in data or len(x) != H or not np.isfinite(x).all():
                raise ValueError(f"bad archive row {uid}")
            data[uid] = x
    if set(data) != set(IDS):
        raise ValueError("missing or extra Hourly ID")
    return np.asarray([data[uid] for uid in IDS])


def hourly_workbook(path):
    check_blob(path.name, path.read_bytes())
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = book["Point Forecasts-Frequency"].iter_rows(values_only=True)
        metrics = next(rows)
        headings = next(rows)
        if (metrics[1], metrics[8], metrics[15]) != ("sMAPE", "MASE", "OWA") or any(
            headings[i] != "Hourly" for i in (6, 13, 20)
        ):
            raise ValueError("published column positions changed")
        scores = {}
        for row in rows:
            if row[6] is None:
                continue
            if row[0] in scores:
                raise ValueError("duplicate published entry")
            scores[row[0]] = np.array([row[6], row[13], row[20]], dtype=float)
    finally:
        book.close()
    if len(scores) != 59 or sum(type(k) is int for k in scores) != 49:
        raise ValueError("expected 49 numeric submissions and ten named methods")
    for record in scores.values():
        np.testing.assert_allclose(
            owa(record[:2], scores["Naive2"][:2]), record[2], atol=1e-12, rtol=0
        )
    return scores


def owa(means, baseline):
    """Ratio of aggregate errors, with equal weight for sMAPE and MASE."""
    if (
        np.any(baseline <= 0)
        or not np.isfinite(baseline).all()
        or not np.isfinite(means).all()
    ):
        raise ValueError("undefined OWA")
    return (means / baseline).mean(axis=-1)


def resample(model, reference, hourly_best):
    """Resample series jointly across models. Preserve all 48 horizons per ID."""
    rng = np.random.default_rng(SEED)
    draws = []
    for _ in range(DRAWS // 100):
        index = rng.integers(0, len(model), size=(100, len(model)))
        base = reference[index].mean(axis=1)
        candidate = owa(model[index].mean(axis=1), base)
        rival = owa(hourly_best[index].mean(axis=1), base)
        draws.extend(zip(candidate, candidate - rival, strict=True))
    return np.percentile(draws, [2.5, 97.5], axis=0).T.tolist()


def wins(a, b):
    return {
        "wins": int(np.sum(a < b)),
        "ties": int(np.sum(a == b)),
        "losses": int(np.sum(a > b)),
    }


def matches(actual, expected):
    """Allow floating-point reduction noise only in finite JSON float leaves."""
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            matches(actual[k], expected[k]) for k in expected
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            matches(a, e) for a, e in zip(actual, expected, strict=True)
        )
    if isinstance(expected, float):
        return (
            math.isfinite(actual)
            and math.isfinite(expected)
            and math.isclose(actual, expected, abs_tol=1e-12, rel_tol=0)
        )
    return actual == expected


def evaluate(data, refit=None):
    predictions, forecast_hash = locked_forecasts(refit)
    for name in CSV_HASHES:
        check_csv(data / name)
    published = hourly_workbook(data / "ranks.xlsx")
    series = training(data / "train.csv")
    y = np.array(read_rows(data / "test.csv", {H}))
    scaled_by = np.array([np.mean(np.abs(x[24:] - x[:-24])) for x in series])
    paths = {
        "model": predictions,
        "naive2": archived(data / "naive2.csv"),
        "last": np.array([[x[-1]] * H for x in series]),
        "seasonal_24": np.array([np.tile(x[-24:], 2) for x in series]),
        "seasonal_168": np.array([x[-168:-120] for x in series]),
        "entry_238": archived(data / "238.csv"),
        "entry_118": archived(data / "118.csv"),
    }
    np.testing.assert_array_equal(paths["seasonal_24"], archived(data / "snaive.csv"))
    errors = {}
    for name, path in paths.items():
        if path.shape != y.shape or not np.isfinite(path).all():
            raise ValueError(f"invalid forecast panel for {name}")
        errors[name] = np.column_stack(error_metrics(y, path, scaled_by))
    means = {name: e.mean(axis=0) for name, e in errors.items()}
    scores = {
        name: {"smape": s, "mase": m, "owa": owa(means[name], means["naive2"])}
        for name, (s, m) in means.items()
    }
    # The workbook calculates ratios after rounding hourly component metrics.
    for name, key in [
        ("naive2", "Naive2"),
        ("last", "Naive"),
        ("seasonal_24", "sNaive"),
        ("entry_238", 238),
        ("entry_118", 118),
    ]:
        np.testing.assert_array_equal(means[name].round(3), published[key][:2])
    official = {key: values[2] for key, values in published.items() if type(key) is int}
    best = min(official, key=official.get)
    if best != 238:
        raise ValueError("unexpected best hourly submission")
    comparable = owa(means["model"].round(3), published["Naive2"][:2])
    interval, paired = resample(errors["model"], errors["naive2"], errors["entry_238"])
    o = scores["model"]["owa"]
    beat_baselines = all(
        o < scores[name]["owa"] for name in ("naive2", "seasonal_24", "seasonal_168")
    )
    return {
        "forecast_commit": LOCK_COMMIT,
        "forecast_sha256": forecast_hash,
        "m4_revision": REVISION,
        "input_sha256": {
            name: digest(data / name) for name in [*CSV_HASHES, "ranks.xlsx"]
        },
        "series": len(IDS),
        "horizon": H,
        "targets": y.size,
        "scores": scores,
        "smape_vs_naive2": wins(errors["model"][:, 0], errors["naive2"][:, 0]),
        "bootstrap": {
            "seed": SEED,
            "draws": DRAWS,
            "model_owa_percentile_95": interval,
        },
        "workbook": {
            "submitted_methods": len(official),
            "model_owa_rounded_inputs": comparable,
            "median_owa": np.median(list(official.values())),
            "best_hourly_id": best,
            "best_hourly_owa": official[best],
            "model_below": sum(int(comparable < v) for v in official.values()),
            "model_above": sum(int(comparable > v) for v in official.values()),
            "model_equal": sum(int(comparable == v) for v in official.values()),
            "hourly_by_owa": [
                {"id": key, "owa": value}
                for key, value in sorted(official.items(), key=lambda item: item[1])
            ],
        },
        "prespecified_check_passed": bool(
            beat_baselines and comparable < np.median(list(official.values()))
        ),
        "exploratory": {
            "smape_vs_entry_238": wins(
                errors["model"][:, 0], errors["entry_238"][:, 0]
            ),
            "relative_owa_reduction_vs_entry_238": 1 - o / scores["entry_238"]["owa"],
            "model_minus_entry_238_owa": o - scores["entry_238"]["owa"],
            "paired_gap_percentile_95": paired,
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("--refit", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = evaluate(args.data, args.refit)
    text = json.dumps(result, indent=2, allow_nan=False)
    if args.check and not matches(
        json.loads(text), json.loads((ORIGIN / "scores.json").read_text())
    ):
        raise SystemExit("scores differ from the recorded result")
    print(text)
