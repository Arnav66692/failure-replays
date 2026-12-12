"""Use an installed KLayout application to test the synthetic read-only demo."""

import argparse
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def check(executable: str, sample: Path, scratch: Path) -> dict:
    def launch(gds: Path, report: Path, expect: str = "") -> dict:
        process = subprocess.run(
            [
                executable,
                "-z",
                "-nc",
                "-rx",
                "-ne",
                gds,
                "-m",
                report,
                "-r",
                HERE / "focus_demo.py",
            ],
            cwd=scratch,
            env={
                **os.environ,
                "KLAYOUT_HOME": str(scratch),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
        if expect:
            if process.returncode != 1 or expect not in process.stderr + process.stdout:
                raise RuntimeError(
                    f"Desktop check did not reject {expect!r} as expected"
                )
            return {"exit": 1, "reason": expect}
        process.check_returncode()
        return json.loads(process.stdout)

    gds, report = sample / "missing.gds", sample / "missing.lyrdb"
    clean = sample / "clean.gds"
    originals = {p: p.read_bytes() for p in [gds, clean, report]}
    opened = launch(gds, report)
    altered = scratch / "changed.lyrdb"
    # Shift both bottom vertices by 100 nm. Area and bounding box stay the same.
    xml = (
        originals[report]
        .replace(b"156.56,26;", b"156.66,26;")
        .replace(b"160.64,26)", b"160.74,26)")
    )
    if xml == originals[report]:
        raise ValueError("Unexpected format for the demo octagon")
    altered.write_bytes(xml)
    result = {
        "headless_view": opened,
        "wrong_layout": launch(clean, report, "Report belongs to different GDS bytes"),
        "wrong_polygon": launch(gds, altered, "Unexpected top-cell polygon"),
    }
    if any(p.read_bytes() != before for p, before in originals.items()):
        raise RuntimeError("Demo inputs changed")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path, help="Example directory from proof.py")
    parser.add_argument(
        "--klayout",
        default="klayout",
        help="Command on PATH or absolute executable path",
    )
    args = parser.parse_args()
    with TemporaryDirectory() as work:
        print(
            json.dumps(
                check(args.klayout, args.sample.resolve(), Path(work)),
                sort_keys=True,
                indent=2,
            )
        )
