"""Run both pinned Python environments. No downloads and no auto-updating baselines."""

import argparse
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def interpreter(label):
    base = Path(os.environ.get("REPLAY_VENV_ROOT") or ROOT).resolve()
    env = base / f".venv-{label}"
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        raise SystemExit(f"Missing {python}. See README.md for setup.")
    return python


def run(label):
    python = interpreter(label)
    process = subprocess.run(
        [str(python), "-B", "-E", "-s", "replay.py", label],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode:
        raise SystemExit(process.stderr or "Replay failed")
    data = json.loads(process.stdout)
    data["sdk_stderr"] = process.stderr.splitlines()
    pins = dict(
        line.split("==") for line in (ROOT / f"requirements-{label}.txt").read_text().splitlines()
    )
    if data["versions"] != pins:
        raise SystemExit(f"Wrong package versions in {python}")
    return data


def unchanged(first, second):
    return json.dumps(first, sort_keys=True, allow_nan=False) == json.dumps(
        second, sort_keys=True, allow_nan=False
    )


def report(result):
    for label, data in result.items():
        versions = data["versions"]
        print(f"\n{label}   openai {versions['openai']}   anthropic {versions['anthropic']}")
        rows = data["rows"]
        mismatches = [r for r in rows if r["mismatch"]]
        for row in mismatches:
            actual = [c["id"] for c in row["typed"]["calls"]] if row["typed"] else "invalid"
            print(
                f"  {row['path']:10} {row['case']:12} {row['expected_ids']} -> {actual}   BLOCK {row['first_difference']}"
            )
        expected = sum(len(r["expected_ids"]) for r in rows)
        observed = sum(len(r["typed"]["calls"]) for r in rows if r["typed"])
        accepted_bad = sum(r["guard"] == "pass" for r in mismatches)
        print(
            f"  Calls {observed}/{expected} present. Divergent turns accepted "
            f"{len(mismatches)} -> {accepted_bad}. Matching turns passed {len(rows) - len(mismatches)}."
        )
        controls = data["injected"].values()
        print(
            f"  Injected only: ordered IDs missed {sum(c['ordered_ids_match'] for c in controls)}/{len(controls)}. "
            f"Guard missed {sum(c['guard'] == 'pass' for c in controls)}/{len(controls)}."
        )
        repair = data["partial_repair"]
        print(
            f"  Simulated insert: typed match {repair['typed_matches_source']}, "
            f"middle JSON {repair['model_dump_json_middle']}, {repair['guard']}."
        )
    before, after = result["old"], result["new"]
    print(
        f"\nSeparate Anthropic false-output control: {before['parsed_output_control']} -> {after['parsed_output_control']}"
    )
    for key in ("rows", "injected", "partial_repair"):
        print(
            f"{key} across pins: {'unchanged' if unchanged(before[key], after[key]) else 'CHANGED (inspect --json)'}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict", action="store_true", help="fail on any unmodified SDK divergence in the newer pair"
    )
    parser.add_argument("--json", action="store_true", help="emit deterministic synthetic evidence")
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify checked-in snapshot and run tests in both environments",
    )
    args = parser.parse_args()
    result = {label: run(label) for label in ("old", "new")}
    encoded = json.dumps(result, indent=2, ensure_ascii=True, allow_nan=False)
    if args.json:
        print(encoded)
    else:
        report(result)
    if args.check:
        if encoded != (ROOT / "results.json").read_text().strip():
            raise SystemExit("Snapshot changed. Inspect --json before revising it.")
        for label in result:
            python = interpreter(label)
            subprocess.run(
                [str(python), "-B", "-E", "-s", "-W", "error", "-m", "unittest", "-q"],
                cwd=ROOT,
                check=True,
            )
    for data in result.values():
        if any(c["guard"] == "pass" for c in data["injected"].values()):
            raise SystemExit("Injected data loss accepted")
    if args.strict and any(row["mismatch"] for row in result["new"]["rows"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
