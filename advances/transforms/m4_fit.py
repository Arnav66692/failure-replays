"""Fit M4 Hourly from one pinned training file. This program never loads test data."""

import argparse
import csv
import hashlib
import json
import platform
from pathlib import Path

import numpy as np

from replay import Model, RunningScale, Work, recursive_path

ORIGIN = Path(__file__).resolve().parent
TRAIN_HASH = "ea59b7783573c49077a835ab6465c7d66f1474783360f310988a9a737fbca62f"
REVISION = "6c1067e5a57161249b17289a565178dc7a3fb3ca"
IDS = tuple(f"H{i}" for i in range(1, 415))
H = 48
BLOCKS = 6
POWER = 4
DECIMALS = 4
DAILY = (1, 2, 3, 4, 22, 23, 24, 25, 26, 47, 48, 49)
DENSE = (*range(1, 49), *range(164, 173))
WEEKLY = (*DAILY, 72, 96, 120, 144, *range(166, 171), 191, 192, 193, 335, 336, 337)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(path, lengths):
    """Drop trailing CSV padding only. Keep every required ID exactly once."""
    data = {}
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.reader(stream)
        next(reader)
        for uid, *values in reader:
            if uid in data:
                raise ValueError(f"duplicate ID {uid}")
            while values and not values[-1]:
                values.pop()
            x = np.asarray(values, dtype=np.float64)
            if len(x) not in lengths or not np.isfinite(x).all():
                raise ValueError(f"{uid} has wrong length or nonfinite values")
            data[uid] = x
    if set(data) != set(IDS):
        raise ValueError("expected exactly H1 through H414")
    return [data[uid] for uid in IDS]


def training(path):
    if digest(path) != TRAIN_HASH:
        raise ValueError("expected the pinned M4 Hourly training CSV")
    return read_rows(path, {700, 960})


def ridge(z, lags, penalty, *, prior=(), difference=False):
    """Fit one-step standardized autoregression with an unpenalized intercept."""
    rows = np.arange(max(lags), len(z))
    x, y = z[rows[:, None] - np.asarray(lags)], z[rows]
    mx, my = x.mean(axis=0), y.mean()
    x -= mx
    target = np.zeros(len(lags))
    for k in prior:
        target[lags.index(k)] = 1 / len(prior)
    weights = np.linalg.solve(
        x.T @ x + penalty * np.eye(len(lags)), x.T @ (y - my) + penalty * target
    )
    return Model(
        float(my - mx @ weights),
        tuple(zip(lags, weights.tolist(), strict=True)),
        difference=difference,
    )


def weekly(x, scale, limit, adjust=False):
    """Repeat a weekly mean. Optionally adjust for the last 96 hours' bias."""
    count = min(limit, (len(x) - (96 if adjust else 0)) // 168)
    lags = tuple((i * 168, 1 / count) for i in range(1, count + 1))
    bias = 0.0
    if adjust:
        bias = float(np.mean([x[-96:] - x[-96 - k : -k] for k, _ in lags]) / scale)
    return Model(bias, lags)


def candidates(mode, x, mean, scale):
    z = (x - mean) / scale
    if mode == "level":
        yield "day", Model(0, ((24, 1.0),))
        yield "week", Model(0, ((168, 1.0),))
        yield "daily_ridge", ridge(z, DAILY, 0.01)
        for size in (24, 48):
            bias = float(np.mean(x[-size:] - x[-size - 24 : -24]) / scale)
            yield f"drift_{size}", Model(bias, ((24, 1.0),))
        yield "two_weeks", weekly(x, scale, 2)
        yield "all_weeks", weekly(x, scale, 6)
    elif mode == "change":
        yield "change_ridge", ridge(z, DENSE, 0.01, difference=True)
    elif mode == "log":
        yield "log_daily_ridge", ridge(z, DAILY, 0.01)
        yield "log_dense_ridge", ridge(z, DENSE, 0.01)
        yield "log_weeks", weekly(x, scale, 6)
        yield "log_weeks_adjusted", weekly(x, scale, 6, adjust=True)
        yield "log_day_prior_2", ridge(z, DENSE, 2, prior=(24,))
        yield "log_day_prior_20", ridge(z, DENSE, 20, prior=(24,))
        yield "log_week_prior", ridge(z, DENSE, 20, prior=(168,))
        yield "log_two_week_prior", ridge(z, WEEKLY, 200, prior=(168, 336))
    else:
        raise ValueError("unknown transformation")


def raw_path(model, x, mean, scale, last):
    """Independent recursion in raw units, using statistics of the entire prefix."""
    lag, weight = zip(*model.lags, strict=True)
    lag = np.asarray(lag)
    intercept = scale * model.intercept + (1 - sum(weight)) * mean
    buf = np.empty(len(x) + H)
    buf[: len(x)] = x
    for i in range(len(x), len(buf)):
        buf[i] = intercept + np.dot(weight, buf[i - lag])
    y = buf[-H:]
    return last + np.cumsum(y) if model.difference else y


def expert_paths(history, states, previous_end, work):
    """Advance three independent scalers. Refit coefficients at each origin."""
    out = {}
    max_error = 0.0
    max_raw_error = 0.0
    full_rows = 0
    for mode, state in states.items():
        x = history
        start = previous_end
        if mode == "log":
            x = np.log(history)
        if mode == "change":
            x = np.diff(history)
            start = max(0, start - 1)
        for value in x[start:]:
            state.add(float(value))
            work.scaler_rows += 1
        mean, scale = state.parameters(work)
        ref_mean, ref_scale = x.mean(), x.std()
        full_rows += len(x)
        if ref_scale < np.finfo(float).eps:
            ref_scale = 1.0
        # Clip only the returned path, never the inputs to subsequent lag steps.
        source = x if mode == "log" else history
        low, high = source.min(), source.max()
        margin = 0.3 * (high - low)
        last = float(history[-1])
        for name, model in candidates(mode, x, mean, scale):
            tail = x[-model.width :].tolist()
            pred = recursive_path(model, H, tail, last, mean, scale, work)
            check = raw_path(model, x, ref_mean, ref_scale, last)
            if not np.isfinite([pred, check]).all() or not np.allclose(
                pred, check, rtol=1e-9, atol=1e-7
            ):
                raise ArithmeticError(f"unclipped parity failed for {name}")
            max_raw_error = max(max_raw_error, float(np.max(np.abs(pred - check))))
            pair = np.clip([pred, check], low - margin, high + margin)
            if mode == "log":
                pair = np.exp(pair)
            pair = np.maximum(pair, 1e-8)
            if not np.isfinite(pair).all() or not np.allclose(
                pair[0], pair[1], rtol=1e-9, atol=1e-7
            ):
                raise ArithmeticError(f"full-history parity failed for {name}")
            max_error = max(max_error, float(np.max(np.abs(pair[0] - pair[1]))))
            out[name] = pair[0]
    return out, max_raw_error, max_error, full_rows


def error_metrics(actual, forecasts, scale):
    """One sMAPE and MASE per series or model, averaged across the horizon."""
    error = np.abs(actual - forecasts)
    denominator = np.abs(actual) + np.abs(forecasts)
    if (
        not np.isfinite(denominator).all()
        or not np.isfinite(scale).all()
        or (denominator <= 0).any()
        or np.any(np.asarray(scale) <= 0)
    ):
        raise ValueError("undefined sMAPE or MASE")
    return (200 * error / denominator).mean(axis=-1), error.mean(axis=-1) / scale


def blend_weights(losses, power):
    """Inverse geometric mean loss. All losses precede the forecast being made."""
    weight = np.exp(-power * np.mean(np.log(np.maximum(losses, 1e-6)), axis=0))
    return weight / weight.sum()


def forecast_one(x, work):
    if (
        len(x) < BLOCKS * H + max(WEEKLY) + 1
        or np.any(x <= 0)
        or not np.isfinite(x).all()
    ):
        raise ValueError("expected sufficient positive, finite hourly history")
    states = {key: RunningScale() for key in ("level", "change", "log")}
    previous = 0
    losses, comparisons = [], []
    worst = 0.0
    raw_worst = 0.0
    full_rows = 0
    for stop in range(len(x) - BLOCKS * H, len(x) + 1, H):
        history = x[:stop]
        paths, raw_error, error, rows = expert_paths(history, states, previous, work)
        previous = stop
        raw_worst = max(raw_worst, raw_error)
        worst = max(worst, error)
        full_rows += rows
        predictions = np.array(list(paths.values()))
        if stop == len(x):
            final = blend_weights(losses, POWER) @ predictions
            if final.shape != (H,) or not np.isfinite(final).all():
                raise ArithmeticError("invalid output path")
            return final, comparisons, raw_worst, worst, full_rows
        truth = x[stop : stop + H]
        scale = np.mean(np.abs(history[24:] - history[:-24]))
        if len(losses) >= 3:
            alternatives = dict(paths)
            for p in (0, 2, 4, 6, 8):
                alternatives[f"blend_power_{p}"] = (
                    blend_weights(losses, p) @ predictions
                )
            comparisons.append(
                {
                    name: error_metrics(truth, path, scale)
                    for name, path in alternatives.items()
                }
            )
        smape, mase = error_metrics(truth, predictions, scale)
        losses.append((smape / 12 + mase) / 2)
    raise RuntimeError("missing final origin")


def source_digests():
    return {
        name: digest(ORIGIN / name)
        for name in ("PROTOCOL.md", "m4_fit.py", "replay.py")
    }


def fit(train_path, output):
    sources = source_digests()
    train = training(train_path)
    work = Work()
    forecasts, cv = [], []
    max_raw_error, max_error, full_rows = 0.0, 0.0, 0
    for x in train:
        forecast, blocks, raw_error, error, rows = forecast_one(x, work)
        forecasts.append(forecast)
        cv.extend(blocks)
        max_raw_error = max(max_raw_error, raw_error)
        max_error = max(max_error, error)
        full_rows += rows
    comparison = {}
    for key in cv[0]:
        s, m = np.mean([record[key] for record in cv], axis=0)
        comparison[key] = {"smape": round(float(s), 6), "mase": round(float(m), 6)}
    if source_digests() != sources or digest(train_path) != TRAIN_HASH:
        raise RuntimeError("inputs changed during training")
    if np.shape(forecasts) != (len(IDS), H) or not np.isfinite(forecasts).all():
        raise ArithmeticError("incomplete or nonfinite panel")
    output.mkdir(parents=True, exist_ok=True)
    path = output / "forecasts.csv"
    with path.open("x", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["id", *(f"F{i}" for i in range(1, H + 1))])
        for uid, row in zip(IDS, forecasts, strict=True):
            writer.writerow([uid, *(f"{y:.{DECIMALS}f}" for y in row)])
    result = {
        "m4_revision": REVISION,
        "train_sha256": TRAIN_HASH,
        "sources_sha256": sources,
        "forecast_sha256": digest(path),
        "python": platform.python_version(),
        "numpy": np.__version__,
        "series": len(IDS),
        "horizon": H,
        "forecast_points": len(IDS) * H,
        "decimal_places": DECIMALS,
        "validation_blocks": BLOCKS,
        "validation_comparison_blocks_per_series": 3,
        "chosen": f"blend_power_{POWER}",
        "validation": comparison,
        "full_prefix_audit": {
            "model_steps": work.model_steps,
            "max_abs_error_unclipped_model_units": max_raw_error,
            "max_abs_error": max_error,
            "atol": 1e-7,
            "rtol": 1e-9,
            "online_scaler_samples": work.scaler_rows,
            "recomputed_scaler_samples": full_rows,
            "extra_boundary_rows": work.boundary_rows,
        },
    }
    with (output / "lock.json").open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("train_csv", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps(fit(args.train_csv, args.output), indent=2))
