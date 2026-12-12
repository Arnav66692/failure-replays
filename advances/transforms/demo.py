"""Offline demo. Use --benchmark for three timed passes at each size."""

import argparse
import json
import platform
from dataclasses import asdict
from statistics import median
from time import perf_counter

from reference import recompute
from replay import Model, Work, replay

MODEL = Model(0.2, ((1, 0.4), (7, -0.15)), rolling=(3, 0.35), difference=True)
H = 3
ATOL = 1e-9


def panel(n):
    return {
        uid: [
            20.0 * i + ((j * (j + i)) % 19) / 4 + (100 * i if j >= size // 2 else 0)
            for j in range(size)
        ]
        for i, (uid, size) in enumerate(zip("abc", (n - 3, n, n + 3)), start=1)
    }


def experiment(n, repeats):
    data = panel(n)

    def measure(engine):
        times = []
        for _ in range(repeats):
            work = Work()
            start = perf_counter()
            rows = list(engine(data, MODEL, H, work))
            times.append(1000 * (perf_counter() - start))
        return rows, work, round(median(times), 3)

    fast, online, online_ms = measure(replay)
    expected, slow, slow_ms = measure(recompute)
    frozen = recompute(data, MODEL, H, Work(), freeze=True)
    max_error = 0.0
    failures = []
    for row, truth, stale in zip(fast, expected, frozen, strict=True):
        for other in (truth, stale):
            if (row.series, row.origin, row.target) != (
                other.series,
                other.origin,
                other.target,
            ):
                raise AssertionError("different forecast keys")
        error = abs(row.value - truth.value)
        if not error <= ATOL:
            raise AssertionError("online replay differs from prefix recomputation")
        max_error = max(max_error, error)
        if abs(stale.value - truth.value) > ATOL:
            failures.append((row, truth, stale))
    if not failures or not online.model_steps == slow.model_steps == len(fast) * H:
        raise AssertionError("missing negative control or mismatched steps")
    first, truth, stale = failures[0]
    return {
        "lengths": list(map(len, data.values())),
        "targets": len(fast),
        "frozen_mismatches": len(failures),
        "first_failure": {**asdict(first), "full": truth.value, "frozen": stale.value},
        "online_max_abs_error": max_error,
        "online": {**asdict(online), "median_ms": online_ms},
        "recompute": {**asdict(slow), "median_ms": slow_ms},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", action="store_true")
    if parser.parse_args().benchmark:
        print(
            json.dumps(
                {
                    "python": platform.python_version(),
                    "platform": [platform.system(), platform.machine()],
                    "repeats": 3,
                    "absolute_tolerance": ATOL,
                    "model": asdict(MODEL),
                    "h": H,
                    "cases": [experiment(n, 3) for n in (32, 64, 128, 256, 512)],
                },
                indent=2,
                allow_nan=False,
            )
        )
    else:
        result = experiment(64, 1)
        first = result["first_failure"]
        print(
            f"Series {first['series']}, origin {first['origin']}, target {first['target']}"
        )
        print(
            f"Frozen {first['frozen']:.6f}   Full {first['full']:.6f}   Online {first['value']:.6f}"
        )
        print(
            f"Mismatches over {result['targets']} targets   frozen {result['frozen_mismatches']}   online 0"
        )
        print(
            f"History rows   full {result['recompute']['history_rows']}   online {result['online']['history_rows']}"
        )
