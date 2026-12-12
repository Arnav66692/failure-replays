"""Measure a local Freqtrade checkout against Cutoff Audit and a separate exhaustive scan."""

import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from candle_audit import Candle, Choice, audit_choices, summarize_findings

HASHES = {
    "1m": "729ecb8fae85dfcc0a5c65a7fa07e4f30f686657f1c7f5a7f2d89a4c9456e1b1",
    "5m": "0f69bafbd194d532896d8e87fdf27c43bb6c6eca292287e2fabc2e8192f59a8b",
}
AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def fixture(checkout, interval):
    path = checkout / "tests" / "testdata" / f"XRP_ETH-{interval}.feather"
    require(
        hashlib.sha256(path.read_bytes()).hexdigest() == HASHES[interval],
        "Fixture mismatch",
    )
    frame = pd.read_feather(path).set_index("date")
    require(
        frame.index.is_monotonic_increasing and frame.index.is_unique, "Invalid dates"
    )
    return frame


def observe(merge, base, info, minutes, *, fill=True):
    merged = merge(
        base.reset_index(), info.reset_index(), f"{minutes}m", "5m", ffill=fill
    )
    pd.testing.assert_frame_equal(
        merged[base.reset_index().columns], base.reset_index()
    )
    choices = []
    for row in merged.itertuples():
        selected = row.date_5m
        if pd.isna(selected):
            require(pd.isna(row.close_5m), "Price without a source")
            source_id = None
        else:
            require(row.close_5m == info.at[selected, "close"], "Close/ID mismatch")
            require(row.open_5m == info.at[selected, "open"], "Open/ID mismatch")
            source_id = selected.isoformat()
        choices.append(
            Choice(
                row.date.isoformat(),
                (row.date + pd.Timedelta(minutes, "min")).value,
                source_id,
            )
        )
    return choices


def evaluate(merge, base, info, minutes):
    choices = observe(merge, base, info, minutes)
    candles = [
        Candle(t.isoformat(), t.value, (t + pd.Timedelta("5min")).value, str(v))
        for t, v in info.close.items()
    ]
    findings = audit_choices(candles, choices)
    # Independent clock arithmetic on the original UTC rows. No shifted merge
    # keys, library ranking helpers, searchsorted or forward fill here.
    changed = 0
    opens = list(info.index)
    for stamp, row in zip(base.index, findings, strict=True):
        cutoff = stamp + pd.Timedelta(minutes, "min")
        latest_open = cutoff - pd.Timedelta("5min")
        latest = max((t for t in opens if t <= latest_open), default=None)
        require(
            row.expected_id == (latest.isoformat() if latest else None),
            "Scan/ID mismatch",
        )
        selected = pd.Timestamp(row.selected_id) if row.selected_id else None
        wait = max(0, (selected - cutoff).value + 300_000_000_000) if selected else 0
        require(row.early_ns == wait, "Scan/time mismatch")
        if selected and latest:
            # A diagnostic boolean feature, never a trading rule.
            changed += bool(
                info.at[selected, "close"] > info.at[selected, "open"]
            ) != bool(info.at[latest, "close"] > info.at[latest, "open"])
    return findings, changed, candles, choices


def summarize_selection(findings):
    # Bind the counts to the ordered actual and expected IDs, cutoffs and leads.
    rows = json.dumps(
        [asdict(row) for row in findings], sort_keys=True, separators=(",", ":")
    )
    return {
        **summarize_findings(findings),
        "audit_sha256": hashlib.sha256(rows.encode("utf-8")).hexdigest(),
    }


def complete_windows(one, five):
    for start, minute in one.groupby(one.index.floor("15min")):
        if len(minute) != 15:
            continue
        info = five.loc[start - pd.Timedelta("5min") : start + pd.Timedelta("10min")]
        require(len(info) == 4, "Expected one prior and three matching candles")
        require(
            minute.resample("5min").agg(AGG).equals(info.iloc[1:]),
            "5-minute OHLCV mismatch",
        )
        yield minute, minute.resample("3min").agg(AGG), info


def replay(checkout):
    sys.path.insert(0, str(checkout))
    from freqtrade.strategy import merge_informative_pair as merge
    from freqtrade.strategy import strategy_helper

    require(
        Path(strategy_helper.__file__).resolve().is_relative_to(checkout),
        "Wrong checkout",
    )
    one, five = fixture(checkout, "1m"), fixture(checkout, "5m")
    cases, aligned, exact, changed, windows = [], [], [], 0, []
    for minute, base, info in complete_windows(one, five):
        windows.append(base.index[0].isoformat())
        findings, flags, _, _ = evaluate(merge, base, info, 3)
        cases.extend(findings)
        changed += flags
        aligned.extend(evaluate(merge, minute, info, 1)[0])
        for choice in observe(merge, base, info, 3, fill=False):
            expected = next(
                (
                    t.isoformat()
                    for t in info.index
                    if t.value + 300_000_000_000 == choice.cutoff_ns
                ),
                None,
            )
            require(choice.selected_id == expected, "Exact-only control changed")
            exact.append(choice.selected_id is not None)

    minute, base, info = next(complete_windows(one, five))
    findings, _, candles, choices = evaluate(merge, base, info, 3)
    target = info.index[2]
    altered = info.copy()
    altered.at[target, "close"] = info.at[target, "high"]
    require(
        altered.at[target, "close"] != info.at[target, "close"],
        "Ineffective perturbation",
    )
    perturbed = observe(merge, base, altered, 3)
    affected, prefix_changes = [], []
    for pos, (old, new) in enumerate(zip(choices, perturbed, strict=True), 1):
        before = (
            info.at[pd.Timestamp(old.selected_id), "close"] if old.selected_id else None
        )
        after = (
            altered.at[pd.Timestamp(new.selected_id), "close"]
            if new.selected_id
            else None
        )
        if before != after:
            affected.append(pos)
        # Supply only the base and informative prefixes actually closed by this decision.
        released = info[
            info.index + pd.Timedelta("5min")
            <= base.index[pos - 1] + pd.Timedelta("3min")
        ]
        prefix = observe(merge, base.iloc[:pos], released, 3)[-1]
        if prefix.selected_id != old.selected_id:
            prefix_changes.append(pos)

    # This uses all the raw minute rows, including gaps. The standard data
    # loader can fill gaps, so keep it separate from the complete-window case.
    raw, raw_flags, _, _ = evaluate(merge, one, five, 1)
    return {
        "complete_windows_utc": windows,
        "three_minute": {**summarize_selection(cases), "direction_changes": changed},
        "aligned_one_minute": summarize_selection(aligned),
        "exact_only": {"checked": len(exact), "nonempty": sum(exact)},
        "raw_one_minute": {**summarize_selection(raw), "direction_changes": raw_flags},
        "first_window": {
            "candles": [asdict(c) for c in candles],
            "choices": [asdict(c) for c in choices],
            "early_seconds": [r.early_ns // 10**9 for r in findings],
            "changed_close_open_utc": target.isoformat(),
            "changed_output_positions": affected,
            "prefix_disagreements": prefix_changes,
        },
    }


if __name__ == "__main__":
    print(
        json.dumps(
            replay(Path(sys.argv[1]).resolve()),
            allow_nan=False,
            sort_keys=True,
            indent=2,
        )
    )
