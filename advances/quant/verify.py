"""Prove the upstream failure, apply the local patch in isolation, then rerun."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVISION = "d4da5d012d9b8110438ea995671c877f1c848b6e"
PATCH = ROOT / "freqtrade-candle-close.patch"
TEST_FILE = "tests/strategy/test_strategy_helpers.py"
FAILURES = {
    "test_merge_informative_pair_non_divisible_timeframes",
    "test_merge_informative_pair_missing_boundary",
    "test_merge_informative_pair_between_closes",
    "test_merge_informative_pair_calendar_closes[quarter]",
    "test_merge_informative_pair_calendar_closes[leap-year]",
    "test_merge_informative_pair_calendar_closes[fixed-vs-calendar]",
    "test_merge_informative_pair_calendar_closes[calendar-base]",
    "test_merge_informative_pair_disjoint_seed_with_later_match",
}


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def run(repo, *argv, expected=0):
    command = [str(item) for item in argv]
    result = subprocess.run(
        command,
        cwd=repo,
        text=True,
        capture_output=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        check=False,
    )
    if result.returncode != expected:
        raise RuntimeError(
            f"{command[0]} exited {result.returncode}\n{result.stdout[-2500:]}\n{result.stderr[-1500:]}"
        )
    return result.stdout


def tests(repo, phase, paths, total, failures):
    report = repo.parent / f"{phase}.xml"
    run(
        repo,
        sys.executable,
        "-B",
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        "--junitxml",
        report,
        *paths,
        expected=int(bool(failures)),
    )
    cases = ET.parse(report).findall(".//testcase")
    actual = {row.attrib["name"] for row in cases if row.find("failure") is not None}
    require(
        len(cases) == total and actual == failures,
        f"Unexpected {phase} test count or failures {actual}",
    )
    require(
        not any(
            row.find("error") is not None or row.find("skipped") is not None
            for row in cases
        ),
        f"Error or skip in {phase}",
    )
    print(
        f"{phase}: {total - len(actual)} passed, {len(actual)} expected failures",
        flush=True,
    )


def verify(source):
    saved = json.loads((ROOT / "evidence.json").read_text(encoding="utf-8"))
    require(saved["revision"] == REVISION, "Unexpected evidence revision")
    require(
        hashlib.sha256(PATCH.read_bytes()).hexdigest() == saved["patch_sha256"],
        "Patch changed",
    )
    with tempfile.TemporaryDirectory(prefix="candle-audit-") as work:
        repo = Path(work) / "checkout"
        run(
            ROOT,
            "git",
            "clone",
            "--quiet",
            "--local",
            "--no-hardlinks",
            "--no-checkout",
            source,
            repo,
        )
        run(repo, "git", "checkout", "--quiet", "--detach", REVISION)
        require(
            run(repo, "git", "rev-parse", "HEAD").strip() == REVISION, "Wrong revision"
        )
        run(repo, "git", "apply", "--check", PATCH)
        tests(repo, "adapter", [ROOT / "test_candle_audit.py"], 11, set())
        before = json.loads(run(repo, sys.executable, "-B", ROOT / "replay.py", repo))
        require(before == saved["before"], "Upstream result changed")
        print(
            "Original fixture replay matched. Testing the patch in a temporary clone.",
            flush=True,
        )
        tests(repo, "original", [TEST_FILE], 35, set())
        run(repo, "git", "apply", f"--include={TEST_FILE}", PATCH)
        tests(repo, "regressions", [TEST_FILE], 45, FAILURES)
        run(repo, "git", "apply", f"--exclude={TEST_FILE}", PATCH)
        run(repo, "git", "diff", "--check")
        run(repo, "git", "apply", "--reverse", "--check", PATCH)
        after = json.loads(run(repo, sys.executable, "-B", ROOT / "replay.py", repo))
        require(after == saved["after"], "Patched result changed")
        tests(
            repo,
            "patched",
            ["tests/strategy", "tests/data/test_converter.py"],
            207,
            set(),
        )
        for name in ("three_minute", "aligned_one_minute", "raw_one_minute"):
            require(
                after[name]["wrong_selections"] == 0,
                f"Incorrect patched choices for {name}",
            )
        require(before["three_minute"]["future_reads"] == 18, "Missing positive cases")
        require(
            after["first_window"]["changed_output_positions"] == [4],
            "Perturbation check failed",
        )
        require(not after["first_window"]["prefix_disagreements"], "Prefix dependence")
        print("PASS. All recorded IDs, timing checks and controls reproduced.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "checkout",
        type=Path,
        help="local Freqtrade clone containing the pinned revision",
    )
    args = parser.parse_args()
    verify(args.checkout.resolve(strict=True))
