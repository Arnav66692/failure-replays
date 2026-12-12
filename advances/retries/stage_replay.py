"""Compare GenerateID, an independent OASIS reader and a pinned upstream parser."""

import argparse
import csv
import hashlib
import importlib.util
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from demo import synthetic_job
from retry_audit import GENERATOR, MISSING, QR, stage_confirms_missing
from retry_audit import classify as assess

PRECHECK = "9b4e7dab6af073d02b81ecc368069540d2f67db9"
EXAMPLES = "8996810e82a95fca8c7604912df89a91f7b9c7c4"
PLATFORM = "13fde14e5dcd2ac29fa5b93e3d726d1c0c7c8fc9"
PARSER = "1661b09fd558bd1729f6e0757e716767b73497708fd7967ecb8f22fc14e0096b"
PRIOR_PATCH = "71f614f8419377f2927ac9a6a373dbc87b5fc0626a798621dbcb1890027a6269"
PATCHED_PARSER = "d2b737cee3fc0cd310e528939bb262d429b294f4a708bff1fd8e3a036a465bd7"
LEGACY = "gf180mcu_ws_ip__id"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_checkout(path, expected):
    head = subprocess.check_output(["git", "-C", path, "rev-parse", "HEAD"], text=True).strip()
    dirty = subprocess.check_output(["git", "-C", path, "status", "--porcelain"])
    if head != expected or dirty:
        raise ValueError(f"Use a clean checkout at {expected}")


def require_digest(path, expected, description):
    if digest(path) != expected:
        raise ValueError(f"Unexpected {description} digest")


def checked_class(classify, text, expected):
    result = classify(text, 1)
    if result != expected:
        raise ValueError(f"Parser matrix changed. Expected {expected}, got {result}")
    return result


def upstream_parser(platform, scratch, patch):
    path = platform / "wafer_space/projects/precheck_parser.py"
    require_digest(path, PARSER, "upstream parser")
    if patch:
        require_digest(patch, PRIOR_PATCH, "prior patch")
        # Keep the optional prior-patch comparison entirely outside the original checkout.
        edited = scratch / "wafer_space/projects/precheck_parser.py"
        edited.parent.mkdir(parents=True)
        edited.write_bytes(path.read_bytes())
        subprocess.run(
            [
                "git",
                "apply",
                "--include=wafer_space/projects/precheck_parser.py",
                str(patch.resolve()),
            ],
            cwd=scratch,
            check=True,
        )
        require_digest(edited, PATCHED_PARSER, "patched parser")
        path = edited
    spec = importlib.util.spec_from_file_location("pinned_parser", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.classify_failure


def legacy_input(source, target):
    import pya

    layout = pya.Layout()
    layout.read(str(source))
    layout.cell(QR).name = LEGACY
    layout.write(str(target))


def capture(script, path, output, identity, cob):
    import gdstk

    output.unlink(missing_ok=True)
    before = digest(path)
    result = subprocess.run(
        [sys.executable, "-B", script, path, output, "--id", identity, "--cob", str(cob)],
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    names = {cell.name for cell in gdstk.read_oas(path).cells}
    after = digest(path)
    if before != after:
        raise ValueError("Input changed during capture")
    return {
        "generator_sha256": digest(script),
        "input_sha256": before,
        "inventory_sha256": after,
        "qr_present": QR in names,
        "child_exit": result.returncode,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "output_created": output.exists(),
    }


def mixed_replay(classify, prior):
    """Synthetic stress cases. No claim that both messages appeared in one real job."""
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["synthetic_case", "parser", "audit_assessment"])
    root = synthetic_job(100)
    for label, extra in (
        ("clean", ""),
        ("deck-crash", "ERROR: RuntimeError: DRC failed for decks"),
        ("timestamped-error", "[09:41:32] ERROR    Subprocess had a non-zero exit."),
        ("terminated", "Killed"),
        ("worker-timeout", "Timeout while waiting for the checker"),
        ("explicit-os-error", "OSError: filesystem failure"),
    ):
        text = MISSING + "\n" + (extra + "\n" if extra else "")
        proof = {**root.proof, "stdout": text}
        decision = assess(replace(root, proof=proof))
        if (decision == "design_candidate") != (label == "clean"):
            raise ValueError("Unexpected mixed diagnostic verdict")
        expected = "design" if prior and label != "explicit-os-error" else "system"
        writer.writerow([label, checked_class(classify, text, expected), decision])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("precheck", "examples", "platform"):
        parser.add_argument(name, type=Path)
    parser.add_argument(
        "--mixed-only", action="store_true", help="replay only generated competing errors"
    )
    parser.add_argument("--prior-patch", type=Path, help="optional local comparison only")
    args = parser.parse_args()
    for repo, sha in (
        (args.precheck, PRECHECK),
        (args.examples, EXAMPLES),
        (args.platform, PLATFORM),
    ):
        verify_checkout(repo, sha)
    script = args.precheck / "scripts/klayout/generate_id.py"
    if digest(script) != GENERATOR:
        raise ValueError("Unexpected generator digest")
    if args.mixed_only:
        with TemporaryDirectory() as directory:
            mixed_replay(
                upstream_parser(args.platform, Path(directory), args.prior_patch),
                bool(args.prior_patch),
            )
        return
    sources = sorted(args.examples.glob("*/*/chip_top.oas"))
    if len(sources) != 8:
        raise ValueError("Expected eight public OASIS layouts")
    report = csv.writer(sys.stdout, lineterminator="\n")
    report.writerow(
        [
            "example",
            "case",
            "qr_present",
            "child_exit",
            "generator_missing_qr",
            "parser_with_assumed_wrapper_exit",
            "confirmed_missing_qr",
            "expected",
        ]
    )
    with TemporaryDirectory() as directory:
        scratch = Path(directory)
        classify = upstream_parser(args.platform, scratch, args.prior_patch)
        legacy = scratch / "legacy.oas"
        for source in sources:
            legacy_input(source, legacy)
            cases = [
                ("original", source, True, "G802ABCD", 0),
                ("renamed", legacy, True, "G802ABCD", 1),
                ("renamed-repeated", legacy, True, "G802ABCD", 1),
                ("invalid-platform-id", legacy, True, "G802ABC", 1),
                ("cob-off", legacy, False, "G802ABCD", 0),
            ]
            for case, path, cob, identity, expected_exit in cases:
                proof = capture(script, path, scratch / "out.oas", identity, cob)
                # Ground truth uses only the independent reader and the actual invocation.
                expected = cob and len(identity) == 8 and not proof["qr_present"]
                if (
                    proof["qr_present"] != (case == "original")
                    or proof["child_exit"] != expected_exit
                ):
                    raise ValueError(f"Unexpected layout or child status for {case}")
                if proof["stderr"] or proof["output_created"] != (expected_exit == 0):
                    raise ValueError(f"Unexpected stderr or output for {case}")
                if case == "invalid-platform-id" and "Length of ID" not in proof["stdout"]:
                    raise ValueError("Unexpected malformed-ID diagnostic")
                confirmed = cob and stage_confirms_missing(proof)
                if confirmed != expected:
                    raise ValueError(f"Independent inventory disagrees for {case}")
                expected_class = "design" if args.prior_patch and expected else "system"
                original = (
                    checked_class(classify, proof["stdout"], expected_class)
                    if expected_exit
                    else "not_applicable"
                )
                report.writerow(
                    [
                        source.parent.relative_to(args.examples).as_posix(),
                        case,
                        proof["qr_present"],
                        proof["child_exit"],
                        proof["stdout"].strip() == MISSING,
                        original,
                        confirmed,
                        expected,
                    ]
                )


if __name__ == "__main__":
    main()
