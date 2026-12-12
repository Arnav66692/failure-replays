"""Show why a correct decoded string alone cannot certify a saved layout."""

import argparse
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from fixtures import CASES, synthetic, write_case
from verify import verify


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        help="New folder for the two synthetic GDS files and manifest",
    )
    args = parser.parse_args()
    if args.output is not None:
        try:
            args.output.mkdir(parents=True)
        except OSError as exc:
            parser.error(str(exc))

    success = True
    with TemporaryDirectory() as folder:
        for case in (
            "clean",
            "missing_module",
            "hidden_overlay",
            "ancestor_array",
            "flat",
        ):
            gds, manifest = write_case(synthetic(), case, Path(folder))
            verdict = verify(gds, manifest)
            passed = verdict["code"] == CASES[case][0]
            if case == "missing_module":
                passed &= verdict.get("decoded_id") == "G802QZ80"
            success &= passed
            print(
                json.dumps(
                    {"case": case, "met_expectation": passed, **verdict}, sort_keys=True
                )
            )
            if args.output is not None:
                if case == "clean":
                    copyfile(gds, args.output / "valid.gds")
                    copyfile(manifest, args.output / "manifest.json")
                elif case == "missing_module":
                    copyfile(gds, args.output / "tampered.gds")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
