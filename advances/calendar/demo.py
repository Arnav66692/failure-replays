"""Summarize measured calendars. Without arguments, display the recorded run."""

import json
import sys
from pathlib import Path


def summarize(directory):
    phases = {}
    for phase in ("stock", "previous", "repaired"):
        data = json.loads((directory / (phase + ".json")).read_text())
        if data["polars"] != directory.name:
            raise RuntimeError("Polars version mismatch")
        cases = data["cases"]
        if (
            len(cases) != 47
            or len({(c["zone"], c["freq"], c["unit"], c["scenario"]) for c in cases})
            != 47
        ):
            raise RuntimeError("The calendar fixture set changed")
        phases[phase] = {
            "outcomes": data["counts"],
            "inputs": sum(c["observed"] for c in cases),
            "expected_rows": sum(c["expected"] for c in cases),
            "inputs_blocked_by_error": sum(
                c["observed"] for c in cases if c["outcome"] == "ComputeError"
            ),
            "missing_in_returned_frames": sum(
                c.get("lost_observations", 0) for c in cases
            ),
        }
        if phase == "previous":
            breakdown = {}
            for c in cases:
                key = c["scenario"]
                breakdown[key] = breakdown.get(key, 0) + c["lost_observations"]
    return {
        "tzdata": data["tzdata"],
        "phases": phases,
        "previous_losses": breakdown,
        "controls": data["controls"],
    }


def show(version, record):
    print(
        f"Polars {version}    exact/47     errors    blocked inputs    missing in returned frames"
    )
    for phase, row in record["phases"].items():
        print(
            f"{phase:13} {row['outcomes'].get('match', 0):8} {row['outcomes'].get('ComputeError', 0):10} "
            f"{row['inputs_blocked_by_error']:17} {row['missing_in_returned_frames']:29}"
        )
    final = record["phases"]["repaired"]
    print(
        f"{final['inputs']} observations → {final['expected_rows']} expected rows. "
        f"{len(record['controls'])} deliberately altered outputs detected.\n"
    )


if __name__ == "__main__":
    records = json.loads(Path(__file__).with_name("results.json").read_text())
    if sys.argv[1:]:
        path = Path(sys.argv[1])
        measured = summarize(path)
        show(path.name, measured)
        if records[path.name] != measured:
            raise SystemExit("Live evidence differs from results.json")
    else:
        print("Recorded run • daily, weekly and monthly civil schedules")
        for version, record in records.items():
            show(version, record)
