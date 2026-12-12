"""Test a specific checkout against a separate, UTC-first civil calendar."""

import argparse
import json
import sys
import zoneinfo
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import cache
from itertools import zip_longest
from pathlib import Path

import polars as pl
import tzdata

# Each anchor is a requested local time, including times that do not exist.
# The fourth field records the expected local resolution on the anchor date.
CASES = [
    ("Australia/Lord_Howe", "2024-10-06T02:15", "1d", "02:30"),
    ("Asia/Kathmandu", "1986-01-01T00:00", "1d", "00:15"),
    ("Pacific/Chatham", "2024-09-29T03:15", "1d", "03:45"),
    ("Antarctica/Troll", "2024-03-31T01:00", "1d", "03:00"),
    ("America/Santiago", "2024-09-08T00:00", "1d", "01:00"),
    ("Africa/Cairo", "2024-04-26T00:00", "1d", "01:00"),
    ("America/Havana", "2024-11-03T00:00", "1d", "00:00"),
    ("Pacific/Apia", "2011-12-30T12:00", "1d", None),
    ("Asia/Kolkata", "2024-10-06T02:15", "1d", "02:15"),
    ("Australia/Lord_Howe", "2024-10-06T02:15", "1w", "02:30"),
    ("Africa/Cairo", "2024-04-26T00:00", "1mo", "01:00"),
    ("America/New_York", "2024-09-03T00:00", "1d", "00:00"),
]
UNITS = {"ms": 1_000, "us": 1_000_000, "ns": 1_000_000_000}


@cache
def choices(zone, requested):
    """Exhaust UTC minutes around a civil day, keeping both occurrences of a fold."""
    local = zoneinfo.ZoneInfo(zone)
    start = requested.replace(tzinfo=UTC, hour=0, minute=0) - timedelta(days=1)
    slots = defaultdict(list)
    for i in range(3 * 24 * 60):
        instant = start + timedelta(minutes=i)
        wall = instant.astimezone(local).replace(tzinfo=None)
        if wall.second != 0:
            raise ValueError("This fixture requires minute-aligned transitions")
        if wall.date() == requested.date() and wall >= requested:
            slots[wall].append(int(instant.timestamp()))
    if not slots:
        return None, []
    earliest = min(slots)
    return earliest.strftime("%H:%M"), slots[earliest]


def reference(zone, anchor, freq, expected_clock):
    """Two IDs use opposite occurrences on a repeated date and different holes."""
    center = datetime.fromisoformat(anchor)
    rows = []
    for n in range(-3, 4):
        if freq == "1mo":  # This cohort is February through July plus January.
            wall = center.replace(month=center.month + n)
        else:
            wall = center + timedelta(days=n * (7 if freq == "1w" else 1))
        clock, instants = choices(zone, wall)
        if n == 0:
            if clock != expected_clock or (len(instants) == 2) != (
                zone == "America/Havana"
            ):
                raise RuntimeError(
                    f"Anchor disagrees with expected transition in {zone}"
                )
        elif len(instants) != 1 or clock != wall.strftime("%H:%M"):
            raise RuntimeError(f"Unexpected transition outside anchor in {zone}")
        if not instants:
            continue
        for series, gap in enumerate((-2, 2)):
            observed = n != gap
            # A real null observation is distinct from a missing row via 'marker'.
            value = None if not observed or n == -1 else 100 * series + n
            marker = f"{series}/{n}" if observed else None
            rows.append((series, instants[0 if series == 0 else -1], value, marker))
    return sorted(rows)


def frame(rows, unit, zone):
    observed = [r for r in rows if r[3] is not None]
    ids, ticks, values, markers = zip(*observed)
    return pl.DataFrame(
        {
            "unique_id": ids,
            "ds": pl.Series(ticks, dtype=pl.Datetime(unit, zone)),
            "y": values,
            "marker": markers,
        }
    )


def classify(actual, expected):
    if actual == expected:
        return "match"
    if [r[:2] for r in actual] != [r[:2] for r in expected]:
        return "time_or_key"
    return "payload"


def controls():
    fold = reference(*CASES[6])
    skipped = reference(*CASES[7])
    checks = {
        "changed_value": (
            fold[:3] + [(*fold[3][:2], 999, fold[3][3])] + fold[4:],
            fold,
        ),
        "dropped_real_null": (fold[:2] + fold[3:], fold),
        "wrong_fold": (fold[:3] + [(0, fold[10][1], *fold[3][2:])] + fold[4:], fold),
        "duplicate_across_skipped_date": (
            skipped[:3] + [skipped[3]] + skipped[3:],
            skipped,
        ),
    }
    outcomes = {k: classify(*pair) for k, pair in checks.items()}
    if "match" in outcomes.values():
        raise RuntimeError("An altered control escaped the comparison")
    return outcomes


def datasets():
    for zone, stamp, freq, clock in CASES:
        rows = reference(zone, stamp, freq, clock)
        for unit, scale in UNITS.items():
            expected = [(uid, t * scale, y, marker) for uid, t, y, marker in rows]
            yield zone, freq, unit, "full", expected, {}
            if freq == "1d" and zone in {
                "Australia/Lord_Howe",
                "America/Santiago",
                "Africa/Cairo",
            }:
                # Start at the shifted instant. The following dates fix the schedule.
                trimmed = [r for r in expected if r[1] >= expected[3][1]]
                yield zone, freq, unit, "start_in_gap", trimmed, {}
            if zone == "America/New_York" and unit == "ns":
                ticks = [(uid, t + 789, y, marker) for uid, t, y, marker in expected]
                for suffix in ("", "-04:00"):
                    bounds = {
                        "start": "2024-08-31T00:00:00.000000789" + suffix,
                        "end": "2024-09-06T00:00:00.000000789" + suffix,
                    }
                    name = "offset_ns" if suffix else "naive_ns"
                    yield zone, freq, unit, name, ticks, bounds


def run(checkout):
    zoneinfo.reset_tzpath(())  # Pin the oracle to the tzdata wheel on every host.
    zoneinfo.ZoneInfo.clear_cache()
    sys.path.insert(0, str(checkout))
    from utilsforecast import preprocessing

    if (
        Path(preprocessing.__file__).resolve()
        != checkout / "utilsforecast/preprocessing.py"
    ):
        raise RuntimeError("Imported a different UtilsForecast checkout")
    cases = []
    for zone, freq, unit, scenario, expected, bounds in datasets():
        df = frame(expected, unit, zone)
        case = {
            "zone": zone,
            "freq": freq,
            "unit": unit,
            "observed": len(df),
            "expected": len(expected),
            "scenario": scenario,
        }
        cases.append(case)
        try:
            result = preprocessing.fill_gaps(df, freq=freq, **bounds)
        except pl.exceptions.ComputeError as exc:
            case.update(outcome="ComputeError", error=str(exc).split(". ")[0])
            continue
        # Compare integer ticks to avoid Python datetime truncating nanoseconds.
        actual = result.with_columns(pl.col("ds").cast(pl.Int64)).rows()
        case["outcome"] = (
            classify(actual, expected) if result.schema == df.schema else "schema"
        )
        case["lost_observations"] = len({r for r in expected if r[3]} - set(actual))
        if case["outcome"] != "match":
            case["first_difference"] = next(
                ([e, a] for e, a in zip_longest(expected, actual) if e != a), None
            )
    counts = {
        status: sum(r["outcome"] == status for r in cases)
        for status in sorted({r["outcome"] for r in cases})
    }
    return {
        "polars": pl.__version__,
        "tzdata": tzdata.__version__,
        "counts": counts,
        "controls": controls(),
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--require-match", action="store_true")
    args = parser.parse_args()
    result = run(args.checkout.resolve(strict=True))
    print(json.dumps(result, indent=2))
    if args.require_match and result["counts"] != {"match": 47}:
        raise SystemExit("Repaired output differs from the reference")
